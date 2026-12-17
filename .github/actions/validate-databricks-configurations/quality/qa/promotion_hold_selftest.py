"""prove the promotion hold rule refuses AND allows, with no network.

why this file exists. a gate that is only ever seen to pass has not been tested. this runs the
real promotion_hold.main against a canned test workspace, so every branch of the rule is
exercised on every pull request.

the canned workspace answers the same 2 jobs REST paths the real one answers, so the code under
test is the shipped code and not a copy.

    python3 promotion_hold_selftest.py            8 cases, exit 0 when all 8 hold
    python3 promotion_hold_selftest.py --disarm   neutralise the rule, exit 1 is the proof

owner - harsh kumar. written 2026-08-09.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import promotion_hold as ph  # noqa: E402

ASOF = "2026-08-05T07:34:11"
BASE = datetime.fromisoformat(ASOF).replace(tzinfo=timezone.utc)


def ms(days_back: float) -> int:
    return int((BASE - timedelta(days=days_back)).timestamp() * 1000)


def legacy(state: str, days_back: float) -> dict:
    return {"run_id": int(ms(days_back)), "start_time": ms(days_back),
            "state": {"result_state": state}}


def modern(code: str, days_back: float) -> dict:
    return {"run_id": int(ms(days_back)) + 1, "start_time": ms(days_back),
            "status": {"termination_details": {"code": code}}}


# the canned test workspace. 1 entry per job name.
#   id     the job id the list path returns
#   runs   every run the runs path can return, before the window filter
WORKSPACE = {
    # the real defect. the test copy ran and failed every time.
    "job_ingestion_fivetran_dbt_cdma_sqe": {
        "id": 711928045741011,
        "runs": [legacy("FAILED", d) for d in (0.1, 0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5)]},
    # a healthy job. many runs, all good.
    "job_ingestion_fivetran_dbt_qsales": {
        "id": 100000000000001,
        "runs": [legacy("SUCCESS", d) for d in (0.2, 1, 2, 3)]},
    "job_ingestion_fivetran_dbt_marketo": {
        "id": 100000000000002,
        "runs": [legacy("SUCCESS", d) for d in (0.3, 2)]},
    # the job exists and it never reached an outcome inside the window.
    "zz_never_ran_khar": {"id": 100000000000003, "runs": []},
    # the only success is older than the 14 day window.
    "zz_stale_success_khar": {
        "id": 100000000000004,
        "runs": [legacy("SUCCESS", 20), legacy("FAILED", 1)]},
    # the outcome sits only in the newer shape.
    "zz_modern_pass_khar": {"id": 100000000000005, "runs": [modern("SUCCESS", 1)]},
    "zz_modern_fail_khar": {"id": 100000000000006, "runs": [modern("INTERNAL_ERROR", 1)]},
}

CALLS: list[str] = []


def canned(url: str, token: str) -> dict:
    """answer the 2 jobs REST paths the rule calls. the query string is parsed, so a change to
    the way the rule builds a url is caught here and not in production."""
    CALLS.append(url)
    parts = urllib.parse.urlsplit(url)
    qs = urllib.parse.parse_qs(parts.query)
    if parts.path.endswith("/jobs/list"):
        name = (qs.get("name") or [""])[0]
        e = WORKSPACE.get(name)
        if not e:
            return {"jobs": []}
        return {"jobs": [{"job_id": e["id"], "settings": {"name": name}}]}
    if parts.path.endswith("/jobs/runs/list"):
        jid = int((qs.get("job_id") or ["0"])[0])
        lo = int((qs.get("start_time_from") or ["0"])[0])
        hi = int((qs.get("start_time_to") or ["0"])[0])
        for e in WORKSPACE.values():
            if e["id"] == jid:
                return {"runs": [r for r in e["runs"] if lo <= r["start_time"] <= hi]}
        return {"runs": []}
    raise AssertionError("the rule called a path the self test does not know - " + parts.path)


CASES = [
    # name, argv, expected exit, a phrase the output must carry
    ("red 1, the real defect. the test copy failed every run",
     ["job_ingestion_fivetran_dbt_cdma_sqe"], 2, "0 of those runs succeeded"),
    ("red 2, the test workspace holds no job of that name",
     ["zz_no_such_job_khar"], 2, "holds no job of that name"),
    ("red 3, the job exists and it reached no outcome in the window",
     ["zz_never_ran_khar"], 2, "reached an outcome 0 times"),
    ("red 4, the only success is older than the window",
     ["zz_stale_success_khar"], 2, "0 of those runs succeeded"),
    ("red 5, a mixed bundle. 1 good job and the defect job",
     ["job_ingestion_fivetran_dbt_qsales",
      "job_ingestion_fivetran_dbt_cdma_sqe"], 2, "1 of 2 jobs did not succeed"),
    ("red 6, the newer outcome shape carries a failure",
     ["zz_modern_fail_khar"], 2, "0 of those runs succeeded"),
    ("green 1, the healthy pair", ["job_ingestion_fivetran_dbt_qsales",
                                   "job_ingestion_fivetran_dbt_marketo"], 0,
     "the production deploy may proceed"),
    ("green 2, the newer outcome shape carries a success",
     ["zz_modern_pass_khar"], 0, "the production deploy may proceed"),
]


def run_case(argv: list[str]) -> tuple[int, str]:
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = ph.main(argv + ["--as-of", ASOF, "--window", "14"])
    return rc, buf.getvalue()


def main() -> int:
    disarm = "--disarm" in sys.argv
    ph.fetch = canned
    # a token and a host, so the rule reaches the canned workspace and never a real one.
    import os
    os.environ["PROMOTION_HOLD_HOST"] = "https://zz-selftest-khar.invalid"
    os.environ["PROMOTION_HOLD_TOKEN"] = "not-a-real-token-selftest-only"
    for k in ("PROMOTION_HOLD_CLIENT_ID", "PROMOTION_HOLD_CLIENT_SECRET"):
        os.environ.pop(k, None)

    if disarm:
        # neutralise the rule the way a careless edit would - allow everything.
        ph.check = lambda host, token, name, asof, win: (True, "ALLOWED " + name)
        print("the rule is DISARMED. a self test that still passes is worthless, so this run "
              "must end with exit 1")

    bad = 0
    for title, argv, want_rc, want_text in CASES:
        rc, out = run_case(argv)
        ok = (rc == want_rc) and (want_text in out)
        print("%-6s %-58s exit %d, wanted %d" % ("PASS" if ok else "FAIL", title, rc, want_rc))
        if not ok:
            bad += 1
            for line in out.strip().splitlines():
                print("         | " + line)

    # the credential rung. no host and no token is exit 3, never a quiet pass.
    os.environ.pop("PROMOTION_HOLD_HOST", None)
    os.environ.pop("PROMOTION_HOLD_TOKEN", None)
    rc, out = run_case(["job_ingestion_fivetran_dbt_qsales"])
    ok = rc == 3 and "could not run" in out
    print("%-6s %-58s exit %d, wanted 3" % ("PASS" if ok else "FAIL",
                                            "red 7, no credential is exit 3", rc))
    if not ok:
        bad += 1

    print("the self test made %d calls to the canned test workspace" % len(CALLS))
    if bad:
        print("the promotion hold self test FAILED on %d of %d cases" % (bad, len(CASES) + 1))
        return 1
    print("the promotion hold self test passed all %d cases" % (len(CASES) + 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
