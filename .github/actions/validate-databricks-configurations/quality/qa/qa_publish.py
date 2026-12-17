"""one way into the result store, shared by every layer.

why it exists. layers 0, 1, 2 and the monitoring net all land in the same table as the
in-pipeline families, so pyramid coverage stays ONE number rather than a spreadsheet of
per-layer tallies. the insert shape is fiddly enough to be worth writing once.

the shape that works. a VALUES list may hold only literals - uuid() and current_timestamp()
are rejected inside an inline table with INVALID_INLINE_TABLE.CANNOT_EVALUATE_EXPRESSION.
so the literals go in VALUES and the generated columns go in the SELECT above it.

a refused write RAISES. it used to print the server error and return the rows written so far,
and no caller compared that number to the rows it sent, so a publish of 0 read exactly like a
publish of 1433. a caller that must not fail a domain build passes on_failure="warn" and gets
the old behaviour with 1 warning line. qa_config_gate.py is that caller.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from _q import q  # noqa: E402

# the literal columns, in the order the VALUES tuple carries them
LIT_COLS = ["run_id", "dataset", "family", "test_name", "status", "severity", "message",
            "execution_point", "environment", "duration_ms", "repo", "config_file",
            "suite_version", "generated_by", "detail", "observed_value", "threshold_value"]

INSERT = """INSERT INTO {store} (
 result_id, run_id, dataset, family, test_name, status, severity, message,
 execution_point, environment, started_at, finished_at, duration_ms,
 repo, config_file, suite_version, generated_by,
 job_run_id, job_id, pipeline_run_id, detail, schema_version, ingested_at,
 observed_value, threshold_value, deviation_pct)
SELECT uuid(), run_id, dataset, family, test_name, status, severity, message,
 execution_point, environment, current_timestamp(), current_timestamp(), duration_ms,
 repo, config_file, suite_version, generated_by,
 NULL, NULL, NULL, parse_json(detail), '2.0.0', current_timestamp(),
 observed_value, threshold_value, NULL
FROM VALUES
{vals}
AS t({cols})"""


class PublishError(RuntimeError):
    """the result store refused a write. the run that produced the evidence must fail."""


def _lit(v):
    """a sql string literal. the BACKSLASH is escaped first, then the quote.

    why the backslash matters. spark sql treats a backslash as an escape character inside a
    string literal, so a payload that carries one is re-read as an escape and the value that
    lands is not the value that was sent. the detail column is parsed with parse_json, so a
    json payload holding an escaped quote arrived as a bare quote and the whole insert failed
    with MALFORMED_RECORD_IN_PARSING.

    found on 2026-08-09 by the change that made this function's caller raise. layer 1 writes
    the java version into its detail payload, and that string carries a quoted version number.
    990 verdicts were refused. before the raise, the same 990 would have been printed as
    published 0 of 990 and the run would have exited 0.
    """
    if v is None:
        return "NULL"
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def _num(v):
    return "NULL" if v is None else str(float(v))


def publish(p, rows: list[dict], family: str, run_id: str, chunk: int = 100,
            on_failure: str = "raise") -> int:
    """rows carry dataset, test_name, status, message and optionally severity, detail,
    observed_value, threshold_value, duration_ms, config_file, execution_point.

    on_failure "raise" is the default and stops the run. on_failure "warn" prints 1 line and
    returns the rows written, and only a caller that must not fail a domain build may use it.
    """
    if on_failure not in ("raise", "warn"):
        raise ValueError(f"on_failure must be 'raise' or 'warn', not {on_failure!r}")
    done = 0
    cols = ", ".join(LIT_COLS)
    # DATABRICKS_WAREHOUSE still wins, so no existing caller changes behaviour. the profile is
    # read only when the environment holds no warehouse id. the Jenkins agent sets no such
    # variable, so without this the insert has a credential and no warehouse and writes nothing.
    wh = (os.environ.get("DATABRICKS_WAREHOUSE") or "").strip() or p.d.get("warehouse_id") or None
    for i in range(0, len(rows), chunk):
        part = rows[i:i + chunk]
        vals = ",\n".join(
            "(" + ", ".join([
                _lit(run_id), _lit(x.get("dataset")), _lit(family), _lit(x.get("test_name")),
                _lit(x.get("status")), _lit(x.get("severity") or "BLOCK"), _lit(x.get("message")),
                _lit(x.get("execution_point") or "pre_deploy"), _lit(p.d["target"]),
                ("NULL" if x.get("duration_ms") is None else str(int(x["duration_ms"]))),
                _lit(p.repo), _lit(x.get("config_file") or (x.get("detail") or {}).get("config")),
                _lit(p.d.get("suite")), _lit(x.get("generated_by") or family),
                _lit(json.dumps(x.get("detail") or {})),
                _num(x.get("observed_value")), _num(x.get("threshold_value"))]) + ")"
            for x in part)
        r = q(INSERT.format(store=p.store, vals=vals, cols=cols), wh=wh, timeout="50s", tries=2)
        if not r.get("ok"):
            why = (f"the result store refused {len(part)} rows at offset {i} of {len(rows)}. "
                   f"store {p.store}, family {family}, run_id {run_id}, "
                   f"{done} rows were written before this. "
                   f"server said - {str(r.get('err'))[:280]}")
            if on_failure == "raise":
                raise PublishError(why)
            print("  WARNING -", why)
            return done
        done += len(part)
    if done != len(rows) and on_failure == "raise":
        # defence in depth. no path above can reach here today, and a future path that returns
        # early must not be able to look like a full write.
        raise PublishError(f"the result store took {done} of {len(rows)} rows into {p.store} "
                           f"as run_id {run_id}, and reported no error")
    return done
