"""C2 - the static config and contract gate. 7 rules, pre-merge, no workspace.

verdict - this module reads the working copy only. it opens the config json files and the
sql files under src/sql. it makes no databricks call and it needs no credential, so it runs
inside a pull request build in seconds and it costs nothing.

the 7 rules come from 34_past_failures/CHECKS_DERIVED.md. they are not invented here.

  c2_r1_key_declared              a key is declared unless the load is a declared append
                                  of an immutable event stream
  c2_r2_append_with_key           append is banned when a key is declared
  c2_r3_overwrite_identity_key    overwrite plus an identity column must declare the
                                  business key too
  c2_r4_config_columns_in_ddl     every column the config writes exists in the target ddl,
                                  and every NOT NULL column of the ddl is written
  c2_r5_producer_contract         a producer object gives every column its consumer names
  c2_r6_framework_view_reentrant  a framework source view that holds a window function or
                                  reads the config target is flagged for review
  c2_r7_utc_read_uses_pacific     a date or range compare on a Pacific-as-UTC column goes
                                  through from_utc_timestamp
  c2_r7_tz_register_resolves      the Pacific-as-UTC column register has an owner
  c2_r8_config_catalog_env_free   a config declared catalog carries no environment token,
                                  because the framework appends one and raises otherwise
  c2_r9_failure_strategy_known    a declared data quality failure_strategy is 1 of the 3
                                  names the framework accepts

the binding rule for all 9 - a rule that cannot resolve its input FAILS. it never passes.
an unearned pass is the exact defect that put 135 false passes on layer 0, so a missing ddl,
an unparsable view or an unowned register reads FAIL and names what is missing.

row shape and the emit helper match qa_layer0.py exactly, so qa_ci.py merges the rows with
no new mechanism. the dataset label uses qa_layer0.qualify(), so C2 rows join to the
certification scope on the same canonical name.

    python qa_c2.py run --repo edh-enterprise-order-management-deng
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from qa_layer0 import config_catalogs, column_index, entries, qualify  # noqa: E402
from qa_repo import Profile  # noqa: E402

TZ_REGISTER = HERE / "tz_utc_pacific_register.json"

# a whole table write. rule 3 reads these.
OVERWRITE = ("overwrite", "reprocess", "type1", "truncate")

# the framework adds these columns after the config, so rule 4 does not ask the config for
# them. measured on the deng repositories - every silver target carries the edh_ audit set.
FRAMEWORK_COLS = {"edh_create_ts", "edh_update_ts", "edh_created_by", "edh_updated_by",
                  "edh_batch_id", "edh_run_id", "edh_source_system", "edh_delete_flag",
                  "edh_is_deleted", "edh_hash_key", "edh_row_hash"}

# the explicit opt out for rule 1. an append of an immutable event stream is the only load
# that may hold no key. the config must say so, because no field in the estate states it
# today and a rule may not infer it. this marker is an addition, recorded in C2_SPEC.md.
IMMUTABLE_MARKERS = ("is_immutable_event_stream", "is_append_only_event_stream")

# rule 9. the 3 names the framework accepts for a data quality failure strategy. COPIED from
# DataQualityProvider in edh-enterprise-dbx-framework-deng, where the constants are declared at
# data_quality/interfaces/data_quality_provider.py lines 7 to 9 and the provider keys
# FAIL_STRATEGY_MAP on them at data_quality/providers/adoc/adoc_provider.py lines 14 to 18.
# do not add a fourth name here. a gate that accepts a name the framework rejects, or rejects a
# name the framework accepts, blocks a change the build would take, and that gate gets switched
# off inside a week.
DQ_FAILURE_STRATEGIES = ("IGNORE", "FAIL_ON_ERROR", "FAIL_FAST")

WINDOW_FN = re.compile(r"\b(row_number|rank|dense_rank|lag|lead|first_value|last_value|"
                       r"nth_value|ntile)\s*\(", re.I)
OVER_CLAUSE = re.compile(r"\bover\s*\(", re.I)

_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_CRE_TABLE = re.compile(r"create\s+(?:or\s+replace\s+)?(?:external\s+|streaming\s+)?table\s+"
                        r"(?:if\s+not\s+exists\s+)?([A-Za-z0-9_.`${}\-]+)", re.I)
_CRE_VIEW = re.compile(r"create\s+(?:or\s+replace\s+)?(?:temporary\s+|temp\s+|materialized\s+)?"
                       r"view\s+(?:if\s+not\s+exists\s+)?([A-Za-z0-9_.`${}\-]+)", re.I)
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_AS_KW = re.compile(r"\sas\s", re.I | re.S)
_TRAIL_ALIAS = re.compile(r"\s+as\s+([A-Za-z_][A-Za-z0-9_]*)\s*$", re.I | re.S)
_SELECT_KW = re.compile(r"^\s*select\s+(?:distinct\s+|all\s+)?", re.I | re.S)
_DATE_CALL = re.compile(r"\b(?:date|to_date|day|trunc|date_trunc|date_format)\s*\(\s*"
                        r"([A-Za-z_][A-Za-z0-9_.]*)", re.I)
_RANGE_CMP = re.compile(r"\b([A-Za-z_][A-Za-z0-9_.]*)\s*(?:>=|<=|>|<|between)\s*"
                        r"(?:'|\"|date|current|timestamp|to_date)", re.I)

# words that are sql, not columns. rule 5 drops them before it tests an expression.
_SQL_WORDS = {"select", "from", "where", "and", "or", "not", "null", "as", "case", "when",
              "then", "else", "end", "cast", "string", "int", "bigint", "decimal", "double",
              "date", "timestamp", "coalesce", "nvl", "trim", "upper", "lower", "substr",
              "substring", "concat", "left", "right", "join", "on", "is", "in", "like",
              "distinct", "current_date", "current_timestamp", "to_date", "date_format",
              "regexp_replace", "lpad", "rpad", "abs", "round", "sum", "max", "min", "count",
              "avg", "true", "false", "if", "ifnull", "nullif", "length", "replace", "split",
              "cast_to", "boolean", "float", "smallint", "tinyint", "struct", "array"}


# ---------------------------------------------------------------- the sql side
def _statements(text: str) -> list[str]:
    """the sql statements of one file, with the comments removed."""
    t = _BLOCK_COMMENT.sub(" ", text)
    t = _LINE_COMMENT.sub(" ", t)
    return [s for s in t.split(";") if s.strip()]


def _balanced(s: str, start: int) -> str:
    """the text inside the bracket pair that opens at start. empty when it does not close."""
    depth, out, quote = 0, [], ""
    for i in range(start, len(s)):
        c = s[i]
        if quote:
            out.append(c)
            if c == quote:
                quote = ""
            continue
        if c in "'\"":
            quote = c
            out.append(c)
            continue
        if c == "(":
            depth += 1
            if depth == 1:
                continue
        elif c == ")":
            depth -= 1
            if depth == 0:
                return "".join(out)
        out.append(c)
    return ""


def _split_top(s: str) -> list[str]:
    """split on the commas that sit outside every bracket and quote."""
    depth, cur, out, quote = 0, [], [], ""
    for c in s:
        if quote:
            cur.append(c)
            if c == quote:
                quote = ""
            continue
        if c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(c)
    if "".join(cur).strip():
        out.append("".join(cur))
    return out


def _view_cols(body: str) -> set[str] | None:
    """the output columns of a view body, or None when they cannot be read.

    None is returned for a star select and for a body that opens with a common table
    expression. a rule that needs the columns must FAIL on None. it must not pass.
    """
    m = _SELECT_KW.match(body)
    if not m:
        return None
    depth, end, quote = 0, -1, ""
    i = m.end()
    low = body.lower()
    while i < len(body):
        c = body[i]
        if quote:
            if c == quote:
                quote = ""
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif depth == 0 and low.startswith("from", i) and (i == 0 or not body[i - 1].isalnum()):
            nxt = i + 4
            if nxt >= len(body) or not (body[nxt].isalnum() or body[nxt] == "_"):
                end = i
                break
        i += 1
    if end < 0:
        return None
    out: set[str] = set()
    for item in _split_top(body[m.end():end]):
        t = item.strip().rstrip()
        if not t or t.endswith("*"):
            return None
        al = _TRAIL_ALIAS.search(t)
        if al:
            out.add(al.group(1).lower())
            continue
        tail = t.split()[-1].strip("`")
        if not _IDENT.fullmatch(tail.split(".")[-1] or ""):
            return None
        out.add(tail.split(".")[-1].lower())
    return out or None


def _env_of(p: Profile) -> str:
    """the value the deploy substitutes for {env} in sql text, for this target.

    the DAB passes the sql runner a job parameter named env, and every resources yml sets
    that parameter to ${var.env}. so {env} resolves to the target's own env VARIABLE, never
    to the target NAME. the 2 agree on dev, tst, stg and prd and they disagree on sbx and
    local, where the target name is sbx or local while var.env stays dev.

    the earlier version used the target name. on sbx it named the producer object
    enterprise_sbx.silver_framework.x while the bundle inventory named the consumer object
    enterprise_dev.silver_framework.x. the 2 never joined, so every C3 graph rule degraded
    to not applicable and C3 reported 4 pass, 0 fail, 650 not applicable and exit 0. that is
    a dead control that reads as a clean one. proven 2026-08-07, see 48_target_matrix.
    """
    return str(p.env)


# the environment tokens the framework refuses at the end of a config declared catalog.
# copied from edh_dbx_framework, processor/source_engine.py and util/notebook_util.py.
_ENV_TOKENS = ("dev", "tst", "test", "stg", "uat", "prd", "prod", "qa")


def _config_catalog(raw: str, p: Profile) -> tuple[str, str]:
    """the catalog a config declared entry resolves to, plus a fault reason.

    the framework owns this rule and the harness copies it rather than invents one. for a
    source_tables entry and for a lookup transformation the framework reads the catalog key,
    refuses it when its last token is an environment, and otherwise APPENDS the environment.
    an absent key falls back to the task parameter, which the bundle already qualified.

        catalog = "enterprise"        ->  enterprise_dev
        catalog = "enterprise_ingest" ->  enterprise_ingest_dev
        catalog = "enterprise_dev"    ->  the framework raises ValueError

    the earlier version passed the key through unchanged, so 11 of 116 wanted objects were
    named enterprise or enterprise_ingest. no catalog of either name exists, so the post
    deploy existence read failed and every row of that layer reported FAIL. proven
    2026-08-07 on the dev warehouse, see 48_target_matrix.

    source - edh-enterprise-dbx-framework-deng, src/python/edh_dbx_framework/processor/
    source_engine.py lines 336 to 341, and util/notebook_util.py lines 123 to 128.
    """
    c = str(raw or "").strip().strip("`")
    if not c:
        return str(p.catalog), ""
    if "{" in c or "$" in c:
        # the framework reads this key literally. no code path substitutes a template in a
        # config value, so the deploy would build enterprise_{env}_dev and find no catalog
        # of that name. the name is still resolved here, so the graph joins and the rule
        # below carries the fault on its own.
        return c.lower(), (f"the config names the catalog {c}. the framework reads this key "
                           f"literally and substitutes no template in it, so the deploy "
                           f"builds a name that no catalog carries. write the catalog "
                           f"without the environment and without a template")
    if c.split("_")[-1].lower() in _ENV_TOKENS:
        return c.lower(), (f"the config names the catalog {c}. the framework appends the "
                           f"environment itself and raises ValueError on a catalog whose "
                           f"last token is already an environment, so this task fails at "
                           f"run time. write the catalog without the environment")
    return f"{c.lower()}_{_env_of(p)}", ""


def _norm_obj(name: str, p: Profile) -> str:
    """the object name in the canonical 3 part lower case form.

    the sql text writes the catalog as a template. 2 forms are live in the estate -
    enterprise_{env} and ${var.env}. both resolve through the target's env variable.
    """
    n = p.resolve(name.strip().strip("`").strip())
    n = n.replace("{env}", _env_of(p)).replace("{catalog}", str(p.catalog))
    n = n.replace("`", "").strip().lower()
    parts = [x for x in n.split(".") if x]
    if len(parts) == 2:
        parts = [str(p.catalog).lower()] + parts
    return ".".join(parts[-3:]) if len(parts) >= 3 else n


def sql_objects(p: Profile) -> dict[str, dict]:
    """every table and view the repository creates, with its columns.

    cols is None when the statement declares no column list and the body could not be read.
    a rule that needs cols must FAIL on None. it must not pass.
    """
    out: dict[str, dict] = {}
    root = p.path
    for f in sorted(glob.glob(str(root / "src/**/*.sql"), recursive=True)):
        rel = os.path.relpath(f, root).replace("\\", "/")
        try:
            text = Path(f).read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for st in _statements(text):
            low = st.lower()
            m = _CRE_TABLE.search(st)
            kind = "table"
            if not m:
                m = _CRE_VIEW.search(st)
                kind = "view"
            if not m:
                continue
            fq = _norm_obj(m.group(1), p)
            if fq.count(".") != 2:
                continue
            open_paren = st.find("(", m.end())
            am = _AS_KW.search(st, m.end())
            as_at = am.start() if am else -1
            cols, notnull = None, set()
            if kind == "view" and as_at >= 0 and (open_paren < 0 or open_paren > as_at):
                cols = _view_cols(st[am.end():])
            elif open_paren >= 0 and (kind == "table" or as_at < 0 or open_paren < as_at):
                body = _balanced(st, open_paren)
                if body:
                    cols, notnull = set(), set()
                    for part in _split_top(body):
                        tok = part.strip().strip("`").split()
                        if not tok:
                            continue
                        c = tok[0].strip("`").lower()
                        if c in ("constraint", "primary", "foreign", "unique", "check"):
                            continue
                        cols.add(c)
                        if re.search(r"\bnot\s+null\b", part, re.I):
                            notnull.add(c)
            prev = out.get(fq)
            if prev and prev.get("cols") and not cols:
                continue
            out[fq] = {"kind": kind, "cols": cols, "notnull": notnull,
                       "file": rel, "sql": low}
    return out


# ---------------------------------------------------------------- the config side
def _lst(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return [str(x) for x in v if isinstance(x, (str, int))]
    return []


def _key(e: dict) -> list[str]:
    """the declared business key. the misspelling primay_key is read as a miss, not a key."""
    return [k for k in _lst(e.get("primary_key")) if str(k).strip()]


def declared_failure_strategies(e: dict) -> list[tuple[str, object]]:
    """every failure_strategy this config entry declares, with the path that declares it.

    the whole entry is walked rather than 2 named blocks. the framework reads the key from
    execution_strategy today and from target_execution_strategy in the same file, and a config
    may hold either, both or neither. a walk finds a third block on the day one appears, and a
    pair of hard coded names would not.
    """
    found: list[tuple[str, object]] = []

    def walk(node, path):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "failure_strategy":
                    found.append((f"{path}.{k}".lstrip("."), v))
                else:
                    walk(v, f"{path}.{k}".lstrip("."))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    walk(e, "")
    return found


def written_columns(e: dict) -> set[str]:
    """every column the config writes to the target."""
    out: set[str] = set()
    for t in e.get("transformations") or []:
        if isinstance(t, dict) and t.get("target_column"):
            out.add(str(t["target_column"]).lower())
        if isinstance(t, dict):
            out |= {c.lower() for c in _lst(t.get("copy_columns"))}
    out |= {c.lower() for c in _lst(e.get("copy_columns"))}
    for s in e.get("source_tables") or []:
        if not isinstance(s, dict):
            continue
        out |= {c.lower() for c in _lst(s.get("copy_columns"))}
        out |= {c.lower() for c in _lst(s.get("timestamp_columns"))}
        for r in (s.get("rename_columns") or []):
            if isinstance(r, dict):
                out.add(str(r.get("target_column") or r.get("new_name") or "").lower())
        for x in (s.get("expressions") or []):
            if isinstance(x, dict) and x.get("target_column"):
                out.add(str(x["target_column"]).lower())
    for k in ("identity_key_column", "effective_from_date", "effective_to_date",
              "is_current", "watermark_column"):
        out |= {c.lower() for c in _lst(e.get(k))}
    out |= {c.lower() for c in _key(e)}
    return {c for c in out if c and c not in ("none", "null")}


def _idents(expr: str) -> set[str]:
    """the columns an expression reads. the output alias is dropped, it is not a read."""
    e = _TRAIL_ALIAS.sub("", str(expr or ""))
    return {m.group(0).lower() for m in _IDENT.finditer(e)
            if m.group(0).lower() not in _SQL_WORDS}


def source_reads(e: dict, p: Profile, lookup_ns: tuple[str, str]) -> list[tuple[str, set[str], str]]:
    """every object this config reads, with the columns it names on that object.

    2 kinds of read exist and both are checked. a source_tables entry is a direct read. a
    transformation of type lookup is a read of a lookup view, and that is the kind the
    die_cost_allocation incident hit.
    """
    out: list[tuple[str, set[str], str]] = []
    for s in e.get("source_tables") or []:
        if not isinstance(s, dict) or not s.get("name"):
            continue
        cat, _fault = _config_catalog(s.get("catalog") or s.get("source_catalog"), p)
        fq = _norm_obj(f"{cat}.{s.get('schema') or ''}.{s['name']}", p)
        cols = {c.lower() for c in _lst(s.get("copy_columns"))}
        cols |= {c.lower() for c in _lst(s.get("timestamp_columns"))}
        cols |= {c.lower() for c in _lst(s.get("watermark_column"))}
        for x in (s.get("expressions") or []):
            if isinstance(x, dict):
                cols |= _idents(str(x.get("expression") or ""))
        out.append((fq, {c for c in cols if c}, "source"))
    lcat, lsch = lookup_ns
    for t in e.get("transformations") or []:
        if not isinstance(t, dict) or t.get("type") != "lookup" or not t.get("lookup_object"):
            continue
        sch = str(t.get("lookup_schema") or lsch or "")
        # the config value goes through the framework rule. the bundle value is a task
        # parameter and the bundle already qualified it, so it is used as it stands.
        lc = (_config_catalog(t.get("lookup_catalog"), p)[0] if t.get("lookup_catalog")
              else (lcat or p.catalog))
        fq = _norm_obj(f"{lc}.{sch}.{t['lookup_object']}", p)
        cols = {c.lower() for c in _lst(t.get("lookup_return_column"))}
        cols |= {c.lower() for c in _lst(t.get("target_columns_in_the_join"))}
        out.append((fq, {c for c in cols if c}, "lookup"))
    # one config names the same lookup view in several transformations. the reads are folded
    # to 1 row per object, so a count of failures counts objects and not transformations.
    merged: dict[tuple[str, str], set[str]] = {}
    for fq, cols, kind in out:
        merged.setdefault((fq, kind), set()).update(cols)
    return [(fq, cols, kind) for (fq, kind), cols in merged.items()]


def norm_config_path(s: str) -> str:
    """the repository relative config path, in lower case.

    a DAB task writes config_path relative to its own resources file, for example
    ../../config/silver/x.json. every other producer in the harness writes the path relative
    to the repository root. the 2 forms must join, so they are folded here.
    """
    t = str(s or "").replace("\\", "/").lower()
    i = t.find("config/")
    return t[i:] if i >= 0 else t.lstrip("./")


def lookup_namespace(p: Profile) -> dict[str, tuple[str, str]]:
    """config path -> the lookup catalog and lookup schema its DAB task passes.

    read from the bundle inventory, never guessed. the task parameters are the authority,
    exactly as they are for the target catalog.
    """
    out: dict[str, tuple[str, str]] = {}
    f = p.out("dab_inventory.json")
    if not f.exists():
        return out
    inv = json.loads(f.read_text(encoding="utf-8"))
    for j in (inv.get("jobs") or {}).values():
        for t in j.get("tasks") or []:
            cfg = t.get("config_path")
            if not cfg:
                continue
            bp = t.get("base_parameters") or {}
            out[norm_config_path(cfg)] = (
                str(bp.get("lookup_catalog") or ""), str(bp.get("lookup_schema") or ""))
    return out


def tz_register() -> tuple[dict, str]:
    """the Pacific-as-UTC column register, and why it does not resolve when it does not."""
    if not TZ_REGISTER.exists():
        return {}, f"the register file is absent - {TZ_REGISTER}"
    try:
        d = json.loads(TZ_REGISTER.read_text(encoding="utf-8"))
    except Exception as ex:
        return {}, f"the register file is not valid json - {ex!r}"
    if not (d.get("columns") or {}):
        return d, "the register holds no column"
    if str(d.get("owner") or "unassigned").strip().lower() in ("", "unassigned", "none", "tbd"):
        return d, ("no person owns the register, so it cannot be trusted as the estate truth. "
                   f"a platform lead must claim it in {TZ_REGISTER.name} and replace the seed")
    return d, ""


# ---------------------------------------------------------------- the audit
def audit(p: Profile) -> list[dict]:
    ents = entries(p.path)
    idx, short = column_index(p)
    cats = {k.split(".")[0] for k in idx}
    by_config = config_catalogs(p)
    objs = sql_objects(p)
    lns = lookup_namespace(p)
    reg, reg_gap = tz_register()
    tz_cols = {sch.lower(): {c.lower() for c in cols}
               for sch, cols in (reg.get("columns") or {}).items()}
    wrapper = str(reg.get("wrapper") or "from_utc_timestamp").lower()
    rows: list[dict] = []

    def emit(name, dataset, ok, msg, cfg=None, sev="BLOCK", skip=False):
        rows.append({"test_name": name, "dataset": dataset,
                     "status": "SKIP" if skip else ("PASS" if ok else "FAIL"),
                     "severity": sev, "message": "" if ok and not skip else msg,
                     "config_file": cfg})

    emit("c2_r7_tz_register_resolves", p.repo, not reg_gap,
         f"rule 7 cannot resolve its input - {reg_gap}. the rule reports FAIL and not PASS "
         f"while the input is missing. owner - platform lead, by 2026-08-21",
         cfg=str(TZ_REGISTER.name))

    for rel, e in ents:
        if "_unparsable" in e:
            continue
        sch = str(e.get("target_catalog") or "") + "." if e.get("target_catalog") else ""
        sch += str(e.get("target_schema") or "")
        tab = str(e.get("target_table") or "")
        if not tab:
            continue
        ds, _how = qualify(sch.strip("."), tab, rel, short, by_config, p.catalog, cats)

        # rule 8. the framework appends the environment to a config declared catalog and
        # raises ValueError when the catalog already ends in one, so the task dies on its
        # first run. the check is free and it runs before the merge.
        declared = [str(s.get("catalog") or s.get("source_catalog") or "")
                    for s in (e.get("source_tables") or []) if isinstance(s, dict)]
        declared += [str(t.get("lookup_catalog") or "")
                     for t in (e.get("transformations") or []) if isinstance(t, dict)]
        faults = [f for f in (_config_catalog(c, p)[1] for c in declared if c) if f]
        emit("c2_r8_config_catalog_env_free", ds, not faults,
             faults[0] if faults else "", rel)

        # rule 9. the data quality provider looks the declared strategy up in a map of 3 names
        # and raises ValueError on a miss. the raise happens BEFORE the asset loop, so the
        # except handler reads 3 asset names the scope never bound and raises
        # UnboundLocalError inside itself. the task then dies naming neither the config, nor
        # the key, nor the file. the name is only read at run time, so no offline check saw it
        # until this one. proven 2026-08-08 on job_data_deng_quality_silver_incremental.
        #
        # the rule blocks ONLY a declared value the framework rejects. an absent key is not
        # blocked here, because a config that never executes a policy never reads it, and a
        # rule that fails a change the build accepts is a rule that gets switched off.
        bad = [(where, val) for where, val in declared_failure_strategies(e)
               if str(val) not in DQ_FAILURE_STRATEGIES]
        emit("c2_r9_failure_strategy_known", ds, not bad,
             (f"{rel} declares failure_strategy '{bad[0][1]}' at {bad[0][0]}. the framework "
              f"accepts {', '.join(DQ_FAILURE_STRATEGIES)} and nothing else, and it raises "
              f"before it reads any asset, so the task dies with UnboundLocalError and names "
              f"neither this file nor this key. use IGNORE to log and carry on, FAIL_ON_ERROR "
              f"to stop on a failed policy, FAIL_FAST to stop on a warning") if bad else "",
             rel)

        strat = str(e.get("merge_strategy") or "").strip().lower()
        key = _key(e)
        ident = str(e.get("identity_key_column") or "").strip()
        immutable = any(bool(e.get(m)) for m in IMMUTABLE_MARKERS)

        # ---- rule 1 - a key is declared
        if immutable and strat == "append":
            emit("c2_r1_key_declared", ds, True, "", rel, skip=True)
        else:
            emit("c2_r1_key_declared", ds, bool(key),
                 f"{rel} declares merge_strategy '{strat or 'none'}' and primary_key "
                 f"{json.dumps(_lst(e.get('primary_key')))}. a load with no key cannot "
                 f"identify a row, so a replay writes a duplicate. declare the business key, "
                 f"or declare is_immutable_event_stream true with merge_strategy append", rel)

        # ---- rule 2 - append with a key
        emit("c2_r2_append_with_key", ds, not (strat == "append" and bool(key)),
             f"{rel} declares merge_strategy 'append' and primary_key {json.dumps(key)}. "
             f"append never matches on the key, so every replay of the same window writes "
             f"the rows again. use merge, or drop the key and declare the stream immutable",
             rel)

        # ---- rule 3 - overwrite plus an identity column
        if any(w in strat for w in OVERWRITE) and ident:
            emit("c2_r3_overwrite_identity_key", ds, bool(key),
                 f"{rel} declares merge_strategy '{strat}' with identity_key_column "
                 f"'{ident}' and primary_key {json.dumps(_lst(e.get('primary_key')))}. the "
                 f"identity column is generated per run, so it hides a duplicate instead of "
                 f"stopping one. declare the business key and dedupe the load to it", rel)
        else:
            emit("c2_r3_overwrite_identity_key", ds, True, "", rel, skip=True)

        # ---- rule 4 - the config columns against the target ddl
        # this rule warns, it does not block. a silver target is often created outside this
        # repository (cross-repo conformed view, or a framework-managed table), so a missing
        # in-repo CREATE is common and not a merge defect. the row still reports FAIL so the
        # gap stays visible, at WARN severity so the gate does not stop the merge on it.
        wrote = written_columns(e)
        tgt = objs.get(ds)
        if tgt is None:
            emit("c2_r4_config_columns_in_ddl", ds, False,
                 f"{rel} writes {len(wrote)} columns to {ds}, and no CREATE statement for "
                 f"{ds} exists under src/ in this repository. the column contract cannot be "
                 f"read, so the rule reports a warning and does not block the merge", rel,
                 sev="WARN")
        elif tgt.get("cols") is None:
            emit("c2_r4_config_columns_in_ddl", ds, False,
                 f"{tgt['file']} creates {ds} with no column list, so the column contract "
                 f"cannot be read from the repository. the rule reports a warning and does not "
                 f"block the merge. declare the column list on the view", rel, sev="WARN")
        else:
            have = set(tgt["cols"])
            missing = sorted(c for c in wrote if c not in have and c not in FRAMEWORK_COLS)
            unfilled = sorted(c for c in tgt["notnull"]
                              if c not in wrote and c not in FRAMEWORK_COLS)
            parts = []
            if missing:
                parts.append(f"the config writes {len(missing)} column(s) the ddl does not "
                             f"hold - {', '.join(missing[:8])}")
            if unfilled:
                parts.append(f"the ddl declares {len(unfilled)} NOT NULL column(s) the config "
                             f"does not write - {', '.join(unfilled[:8])}")
            emit("c2_r4_config_columns_in_ddl", ds, not parts,
                 f"{rel} against {tgt['file']} - " + ". ".join(parts), rel, sev="WARN")

        # ---- rule 5, 6 and 7 - per object read
        reads = source_reads(e, p, lns.get(norm_config_path(rel), ("", "")))
        r5_bad, r5_seen = [], 0
        r6_bad = []
        for fq, cols, kind in reads:
            src = objs.get(fq)
            if src is None:
                continue
            r5_seen += 1
            if src.get("cols") is None:
                if src["kind"] == "view":
                    r5_bad.append(f"{fq} is created by {src['file']} with no column list, so "
                                  f"its output contract cannot be read")
                continue
            gone = sorted(c for c in cols if c not in src["cols"])
            if gone:
                r5_bad.append(f"{fq} ({kind}, created by {src['file']}) does not give "
                              f"{len(gone)} column(s) this config reads - {', '.join(gone[:8])}")
            if kind == "source" and "framework" in fq.split(".")[1]:
                body = src["sql"]
                if OVER_CLAUSE.search(body) or WINDOW_FN.search(body):
                    r6_bad.append(f"{fq} ({src['file']}) holds a window function")
                # the match is on a whole identifier. a plain substring test read the target
                # "orders" inside the unrelated name "orders_raw" and raised a false warning.
                # the self test found it, case c2_r6_framework_view_reentrant clean.
                tab_only = ds.split(".")[-1]
                if (tab_only != fq.split(".")[-1]
                        and re.search(rf"\b{re.escape(tab_only)}\b", body)):
                    r6_bad.append(f"{fq} ({src['file']}) reads the target {ds} of this config")
        if r5_seen == 0:
            emit("c2_r5_producer_contract", ds, True,
                 "no object this config reads is produced inside this repository", rel,
                 skip=True)
        else:
            emit("c2_r5_producer_contract", ds, not r5_bad,
                 f"{rel} - " + ". ".join(r5_bad[:4]), rel)
        if r6_bad:
            emit("c2_r6_framework_view_reentrant", ds, False,
                 f"{rel} - " + ". ".join(sorted(set(r6_bad))[:4]) +
                 ". a window function or a self read makes the load order matter, so review "
                 "it before merge", rel, sev="WARN")
        else:
            emit("c2_r6_framework_view_reentrant", ds, True, "", rel, sev="WARN")

        # ---- rule 7 - a Pacific-as-UTC read
        watched: set[str] = set()
        for s in e.get("source_tables") or []:
            if isinstance(s, dict):
                watched |= tz_cols.get(str(s.get("schema") or "").lower(), set())
        if not watched:
            emit("c2_r7_utc_read_uses_pacific", ds, True,
                 "this config reads no schema the register lists", rel, skip=True)
        else:
            bad = []
            for txt, where in _tz_texts(e, rel):
                low = txt.lower()
                for m in list(_DATE_CALL.finditer(low)) + list(_RANGE_CMP.finditer(low)):
                    col = m.group(1).split(".")[-1]
                    if col not in watched:
                        continue
                    span = low[max(0, m.start() - 60):m.end() + 10]
                    if wrapper in span:
                        continue
                    bad.append(f"{where} reads '{col}' as '{txt.strip()[:70]}'")
            emit("c2_r7_utc_read_uses_pacific", ds, not bad,
                 f"{rel} - " + ". ".join(sorted(set(bad))[:4]) +
                 f". the column holds a Pacific instant stored as UTC, so a bare date or "
                 f"range compare moves the row into the wrong day. wrap it with "
                 f"{wrapper}(col, 'America/Los_Angeles')", rel)
    return rows


def _tz_texts(e: dict, rel: str) -> list[tuple[str, str]]:
    """every place a config writes sql text that rule 7 must read."""
    out = []
    for s in e.get("source_tables") or []:
        if not isinstance(s, dict):
            continue
        for k in ("where_clause", "filter", "source_filter", "join_condition"):
            if s.get(k):
                out.append((str(s[k]), f"{rel} source_tables.{k}"))
        for x in (s.get("expressions") or []):
            if isinstance(x, dict) and x.get("expression"):
                out.append((str(x["expression"]), f"{rel} source_tables.expressions"))
    for k in ("combined_where_clause", "post_transformation_filter", "filter_condition",
              "pre_sql", "update_logic"):
        if e.get(k):
            out.append((str(e[k]), f"{rel} {k}"))
    for t in e.get("transformations") or []:
        if isinstance(t, dict) and t.get("expression"):
            out.append((str(t["expression"]), f"{rel} transformations.expression"))
        if isinstance(t, dict) and t.get("join_condition"):
            out.append((str(t["join_condition"]), f"{rel} transformations.join_condition"))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "publish"])
    ap.add_argument("--repo", default="edh-enterprise-accounting-deng")
    a = ap.parse_args()
    p = Profile.load(a.repo)

    t0 = time.time()
    rows = audit(p)
    n = Counter(r["status"] for r in rows)
    by_check = defaultdict(Counter)
    for r in rows:
        by_check[r["test_name"]][r["status"]] += 1

    rep = {"repo": p.repo, "layer": "c2", "n": len(rows),
           "n_pass": n["PASS"], "n_fail": n["FAIL"], "n_skip": n["SKIP"],
           "duration_s": round(time.time() - t0, 1),
           "by_check": {k: dict(v) for k, v in sorted(by_check.items())},
           "results": rows}
    p.out("layerc2.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")

    print(f"C2 - {n['PASS']} pass, {n['FAIL']} fail, {n['SKIP']} not applicable "
          f"in {rep['duration_s']}s")
    for k, v in sorted(by_check.items()):
        print(f"  {v.get('PASS', 0):5d} pass {v.get('FAIL', 0):5d} fail "
              f"{v.get('SKIP', 0):5d} n/a   {k}")
    print("->", p.out("layerc2.json"))

    if a.cmd == "publish":
        from qa_publish import publish
        run_id = f"c2_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
        pub = [{**r, "execution_point": "pre_merge", "generated_by": "qa_c2.py",
                "detail": {"layer": "c2", "config": r.get("config_file")}} for r in rows]
        print(f"published {publish(p, pub, 'static_contract', run_id)} of {len(pub)} "
              f"as run_id {run_id}")


if __name__ == "__main__":
    main()
