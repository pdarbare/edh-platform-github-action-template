"""refuse a production deploy of a job that never passed in the test workspace.

the defect this closes. on 2026-08-05 the job job_ingestion_fivetran_dbt_cdma_sqe was created in
4 workspaces in this order - dev 04:41:19, tst 04:45:38, stg 04:50:37, prd 07:34:11. by 05:00:04
the test and the staging copy had already started to fail, and they went on to fail 205 runs of
205. production took the job anyway 2 hours 34 minutes later and failed 5 runs of 5. 2 people
then paused it by hand in 3 workspaces. nothing in the deploy path read the test result. the
development copy passed 149 of 157 runs, and development alone was enough to reach production.

the rule. a job may go to production only when a job of the SAME NAME succeeded at least once in
the test workspace inside the window. the name is the join key and it holds - a bundle sets a
literal job name with no per target prefix, so the test and the production copy carry the
identical name.

how this reads the test workspace. it calls the jobs REST interface of the test workspace. it
does NOT read a system table, so it needs no SQL warehouse and no account level grant. the
credential is the test service principal that Jenkins already holds as
edh-dbxwf-<domain>-tst, and the deploy stage binds it beside the production credential.

the trap this naming avoids. the production credential is already in the environment when this
runs, under the DATABRICKS_ names. a gate that read those names would ask PRODUCTION whether the
job passed, and a job that is already in production always answers yes. so every name this file
reads starts with PROMOTION_HOLD_, and none of them is a DATABRICKS_ name.

    PROMOTION_HOLD_HOST           the test workspace url
    PROMOTION_HOLD_TOKEN          a personal access token, rung 1
    PROMOTION_HOLD_CLIENT_ID      a service principal id, rung 2
    PROMOTION_HOLD_CLIENT_SECRET  its secret. rung 2 exchanges it for a bearer token

usage
  python3 promotion_hold.py <job name> [<job name> ...]
  python3 promotion_hold.py --bundle bundle.json
  python3 promotion_hold.py --window 30 --as-of 2026-08-05T07:34:11 <job name>

exit codes
  0  every job named may go to production
  2  at least 1 job is refused
  3  the gate itself could not run, so it refuses by default

owner - harsh kumar. written 2026-08-09.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _q import _oauth, _open, _norm_host  # noqa: E402

# how far back a successful test run still counts. 14 days holds 1 sprint.
WINDOW_DAYS = 14

# a run that ended well. the jobs interface answers SUCCESS. a maintenance window skip answers
# nothing, and it is not a pass.
GOOD = "SUCCESS"


def fetch(url: str, token: str) -> dict:
    """1 GET against the test workspace. replaced by the self test, so the rule is provable
    without a network."""
    req = urllib.request.Request(url, method="GET")
    req.add_header("Authorization", "Bearer " + token)
    return json.loads(_open(req, timeout=90).decode())


def _creds() -> tuple[str, str, str]:
    """returns the test host, a bearer token and 1 error. never returns a secret."""
    host = _norm_host(os.environ.get("PROMOTION_HOLD_HOST") or "")
    token = (os.environ.get("PROMOTION_HOLD_TOKEN") or "").strip()
    cid = (os.environ.get("PROMOTION_HOLD_CLIENT_ID") or "").strip()
    secret = (os.environ.get("PROMOTION_HOLD_CLIENT_SECRET") or "").strip()
    if not host:
        return "", "", ("PROMOTION_HOLD_HOST is not set, so the gate cannot name the test "
                        "workspace")
    if token:
        return host, token, ""
    if cid and secret:
        tok, err = _oauth(host, cid, secret)
        if err:
            return host, "", err
        return host, tok, ""
    return host, "", ("no test credential is set. give PROMOTION_HOLD_TOKEN, or "
                      "PROMOTION_HOLD_CLIENT_ID with PROMOTION_HOLD_CLIENT_SECRET")


def job_ids(host: str, token: str, name: str) -> list[int]:
    """every job in the test workspace with this exact name."""
    url = (host + "/api/2.2/jobs/list?limit=25&name="
           + urllib.parse.quote(name, safe=""))
    d = fetch(url, token)
    out = []
    for j in (d.get("jobs") or []):
        got = ((j.get("settings") or {}).get("name") or "").strip()
        if got == name and j.get("job_id") is not None:
            out.append(int(j["job_id"]))
    return out


def _ended_well(run: dict) -> bool:
    """the jobs interface carries the outcome under 2 shapes. read both, so a shape change
    reads as a failure and never as a silent pass."""
    legacy = ((run.get("state") or {}).get("result_state") or "").upper()
    modern = (((run.get("status") or {}).get("termination_details") or {})
              .get("code") or "").upper()
    return legacy == GOOD or modern == GOOD


def runs_in_window(host: str, token: str, jid: int, start_ms: int,
                   end_ms: int) -> tuple[int, int]:
    """returns (runs that reached an outcome, runs that succeeded) for 1 job."""
    seen, passed, page, guard = 0, 0, "", 0
    while guard < 20:
        guard += 1
        url = (host + "/api/2.2/jobs/runs/list?expand_tasks=false&limit=25"
               + "&job_id=" + str(jid)
               + "&start_time_from=" + str(start_ms)
               + "&start_time_to=" + str(end_ms))
        if page:
            url += "&page_token=" + urllib.parse.quote(page, safe="")
        d = fetch(url, token)
        for r in (d.get("runs") or []):
            legacy = ((r.get("state") or {}).get("result_state") or "").strip()
            modern = (((r.get("status") or {}).get("termination_details") or {})
                      .get("code") or "").strip()
            if not legacy and not modern:
                continue
            seen += 1
            if _ended_well(r):
                passed += 1
        page = (d.get("next_page_token") or "").strip()
        if not page:
            break
    return seen, passed


def check(host: str, token: str, name: str, asof: datetime,
          win: int) -> tuple[bool, str]:
    """returns (allow, message) for 1 job name."""
    end_ms = int(asof.timestamp() * 1000)
    start_ms = int((asof - timedelta(days=win)).timestamp() * 1000)
    ids = job_ids(host, token, name)
    if not ids:
        return False, ("REFUSED %s - the test workspace holds no job of that name, so nothing "
                       "in test has exercised this change" % name)
    seen = passed = 0
    for jid in ids:
        s, p = runs_in_window(host, token, jid, start_ms, end_ms)
        seen += s
        passed += p
    stamp = asof.strftime("%Y-%m-%dT%H:%M:%S")
    if seen == 0:
        return False, ("REFUSED %s - the test job exists and it reached an outcome 0 times in "
                       "the %d days to %s" % (name, win, stamp))
    if passed == 0:
        return False, ("REFUSED %s - the test job ran %d times in the %d days to %s and 0 of "
                       "those runs succeeded" % (name, seen, win, stamp))
    return True, ("ALLOWED %s - the test job ran %d times in the %d days to %s and %d of those "
                  "runs succeeded" % (name, seen, win, stamp, passed))


def names_from_bundle(path: str) -> list[str]:
    """every job name in the output of databricks bundle validate --output json."""
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    jobs = ((d.get("resources") or {}).get("jobs") or {})
    out = sorted({(j.get("name") or "").strip() for j in jobs.values() if j.get("name")})
    return [n for n in out if n]


def parse_asof(text: str) -> datetime:
    t = (text or "").strip().replace("Z", "")
    if not t:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(t).replace(tzinfo=timezone.utc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("names", nargs="*")
    ap.add_argument("--bundle", default="")
    ap.add_argument("--window", type=int, default=WINDOW_DAYS)
    ap.add_argument("--as-of", dest="asof", default="")
    a = ap.parse_args(argv)

    names = list(a.names)
    if a.bundle:
        try:
            names += names_from_bundle(a.bundle)
        except Exception as e:                                   # noqa: BLE001
            print("the promotion hold gate could not read the bundle file %s - %s"
                  % (a.bundle, type(e).__name__))
            return 3
    names = sorted(set(n for n in names if n.strip()))
    if not names:
        print("the promotion hold gate read 0 job names, so it refuses the deploy. a bundle "
              "with no job is not evidence that the change passed in test")
        return 3

    host, token, err = _creds()
    if err or not token:
        print("the promotion hold gate could not run - " + (err or "no token was resolved"))
        return 3

    asof = parse_asof(a.asof)
    print("the promotion hold gate reads %s. window %d days to %s. %d job names"
          % (host, a.window, asof.strftime("%Y-%m-%dT%H:%M:%S"), len(names)))

    bad = 0
    for n in names:
        try:
            ok, msg = check(host, token, n, asof, a.window)
        except urllib.error.HTTPError as e:
            print("the promotion hold gate could not read the test workspace - HTTP %d %s"
                  % (e.code, e.reason))
            return 3
        except Exception as e:                                   # noqa: BLE001
            print("the promotion hold gate could not read the test workspace - %s %s"
                  % (type(e).__name__, str(e)[:200]))
            return 3
        print("  " + msg)
        if not ok:
            bad += 1

    if bad:
        print("the production deploy is REFUSED. %d of %d jobs did not succeed in the test "
              "workspace. fix the test failure, deploy to test first, or record an exception "
              "with the release approvers" % (bad, len(names)))
        return 2
    print("every job succeeded in the test workspace. the production deploy may proceed")
    return 0


if __name__ == "__main__":
    t0 = time.time()
    rc = main()
    print("the promotion hold gate finished in %.1f seconds with exit %d"
          % (time.time() - t0, rc))
    sys.exit(rc)
