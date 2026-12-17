"""the pre merge gate for the config contract rules (c2) and the deploy order graph (c3).

what this is for. `qa_ci.py` is the workstation entry point and it runs 5 layers, 2 of which
need pyspark and a databricks warehouse. a build agent that runs on every pull request cannot
pay for those. layers c2 and c3 read the repository working copy only, so they run in under
1 second on 84 configs and they can sit on the critical path of a build.

    python qa_config_gate.py --input-dir . --freeze    measure now and write the ratchet
    python qa_config_gate.py --input-dir .             gate, exit 1 on a regression

adoption. the gate reads `tests/qa/qa_gate.yml` in the repository under test. no file means
the repository has not adopted, and the gate exits 0 and says so. that keeps a shared library
change from stopping 49 builds on the day it merges, and adoption stays 1 file.

the ratchet. `tests/qa/qa_baseline.json` records the FAIL count per check that already
existed when the repository adopted. the gate fails on a count ABOVE that number, so
inherited debt does not block every change while a NEW instance of the same defect does.
the baseline is written by --freeze, never by the run being judged. validate.py in the same
stage calls this file a grandfather file, so --grandfather-file and
--freeze-grandfather-file are accepted here too and they name the same file. 1 word, 1
meaning, across both gates of the stage.

exit codes - 0 clean, within baseline, or not adopted. 1 a regression. 2 the gate could not
run, which is never reported as clean.

what makes a failure honest. a check that cannot resolve its input FAILS. a layer that
produced no result file, or 0 assertions, stops the build with exit 2 rather than passing.
green because nothing ran is the worst verdict a gate can give.

the arm inventory. the baseline also records WHICH checks ran when it was frozen, not only how
many rows each one failed. an earlier version compared the current counts against the baseline
and nothing else. a check that stopped running had no entry in the current counts, so it could
not exceed its baseline, and it was not printed either. on 2026-08-08 rule 4 was neutralised in
a copy of this tree, 358 known failing configs went unchecked, and this file printed CONFIG
GATE PASS with exit 0. that is the same defect this gate exists to catch, one level up. a
baseline check that reports 0 rows now, or reports only skips where it once asserted, exits 2.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from qa_repo import Profile  # noqa: E402

PY = sys.executable
DECL = "tests/qa/qa_gate.yml"
BASELINE = "tests/qa/qa_baseline.json"
LAYERS = (("c2", "qa_c2.py", "config contracts"), ("c3", "qa_c3.py", "deploy order"),
          ("c4", "qa_c4.py", "raw sql"))
# c5 compares all 4 deploy targets to each other. it is not in LAYERS, because 37 of the 83
# bundles fail its tag rule on the day it lands and the ratchet would block them all. a
# repository turns it on in its own declaration, the same way a repository adopts the gate.
PARITY = ("c5", "qa_c5.py", "environment parity")


def sh(args: list[str], timeout: int = 1800) -> tuple[int, str]:
    r = subprocess.run(args, cwd=HERE, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def declaration(root: Path) -> dict | None:
    """the repository's own adoption file. None means the repository has not adopted."""
    f = root / DECL
    if not f.exists():
        return None
    import yaml
    y = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    g = y.get("gate") or {}
    # the parity block. off unless the repository asks for it, and every rule is switchable
    # so a repository can adopt 1 rule at a time instead of all 5 on 1 day.
    par = g.get("parity") or {}
    rules = par.get("rules")
    if isinstance(rules, dict):
        rules = [k for k, v in rules.items() if v]
    return {"repo": str(g.get("repo") or root.name),
            "target": str(g.get("target") or "dev"),
            "enforcement": str(g.get("enforcement") or "block").lower(),
            "baseline": str(g.get("baseline") or BASELINE),
            "parity": bool(par.get("enabled")),
            "parity_rules": [str(r) for r in (rules or [])]}


def bind(root: Path, d: dict, rebind: bool = False) -> Profile:
    """write the profile the layers read, so they point at this checkout and not a clone.

    the profile is written rather than passed, because every module in the harness reads a
    Profile and none of them takes a path. that is the existing contract and this keeps it.

    a profile that already names a different tree stops the run. an earlier version printed the
    difference and carried on, so the gate judged a tree the caller did not name and reported a
    verdict about it. on 2026-08-07 that failed --input-dir _armE on the contents of _armD.
    overwriting the profile without being asked is also wrong, because a workstation may pin a
    snapshot on purpose, so the caller chooses with --rebind.

    the deploy target is different. the declaration is committed to the repository under test
    and the profile is local scratch, so the declaration always wins on target. an earlier
    version kept the target the profile was first written with. the bundle inventory then
    resolved every ${var.*} for the declared target while the layers named a catalog for the
    old target, and the 2 names never joined. on 2026-08-07 a prd run against the accounting
    repository reported 146 failures that do not exist. proven in 49_accounting_adopt.
    """
    prof = HERE / "profiles" / f"{d['repo']}.json"
    prof.parent.mkdir(parents=True, exist_ok=True)
    if prof.exists() and not rebind:
        p = Profile.load(d["repo"])
        if p.path.resolve() != root:
            print(f"the gate cannot run - profile {prof.name} names {p.path} and the caller "
                  f"named {root}. the gate will not report a verdict about a tree you did not "
                  f"name. run again with --rebind to point the profile at {root}, or delete "
                  f"{prof}")
            sys.exit(2)
        old = json.loads(prof.read_text(encoding="utf-8"))
        if str(old.get("target")) != d["target"]:
            old["target"] = d["target"]
            prof.write_text(json.dumps(old, indent=1), encoding="utf-8")
            p = Profile.load(d["repo"])
        return p
    prof.write_text(json.dumps({"repo": d["repo"], "local_path": str(root).replace("\\", "/"),
                                "target": d["target"]}, indent=1), encoding="utf-8")
    return Profile.load(d["repo"])


def run_layers(p: Profile, target: str, layers=LAYERS, parity_rules=()) -> tuple[list[dict],
                                                                                dict, dict]:
    """build the bundle inventory, then run each layer. a dead layer stops the build.

    the third return value is the arm inventory - every check that produced a row in this run,
    with its PASS, FAIL and SKIP counts. the layers already write it as `by_check`, so this
    only collects it. the gate needs it to tell "0 failures" apart from "the check is gone".
    """
    rc, out = sh([PY, "acct_dab_inventory.py", "--repo", p.repo, "--target", target])
    inv = p.out("dab_inventory.json")
    if not inv.exists() or not json.loads(inv.read_text(encoding="utf-8")):
        print("the gate cannot run - the bundle inventory is missing or empty")
        print(out[-600:])
        sys.exit(2)

    findings, meta, dead, ran = [], {}, [], {}
    for layer, script, title in layers:
        args = [PY, script, "run", "--repo", p.repo]
        if layer == "c5" and parity_rules:
            args += ["--rules", ",".join(parity_rules)]
        rc, out = sh(args)
        f = p.out(f"layer{layer}.json")
        if not f.exists():
            dead.append(f"layer {layer} produced no result file")
            print(out[-600:])
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        if not d.get("n"):
            dead.append(f"layer {layer} asserted 0 things")
            continue
        findings += [dict(x, layer=layer) for x in d["results"]]
        meta[f"layer{layer}"] = {"n": d["n"], "pass": d["n_pass"], "fail": d["n_fail"],
                                 "skip": d["n_skip"], "s": d["duration_s"]}
        for name, st in (d.get("by_check") or {}).items():
            r = ran.setdefault(name, {"PASS": 0, "FAIL": 0, "SKIP": 0, "layer": layer})
            for k in ("PASS", "FAIL", "SKIP"):
                r[k] += int(st.get(k, 0))
        print(f"layer {layer} {title} - {d['n_pass']} pass, {d['n_fail']} fail, "
              f"{d['n_skip']} not applicable, {d['duration_s']}s")
    if dead:
        print("the gate cannot run -", "; ".join(dead))
        print("a layer that was asked to run and produced nothing is a broken gate, not a "
              "clean one. this is almost always a missing python package on the agent")
        sys.exit(2)
    return findings, meta, ran


# the environment variables Jenkins sets on every build. the result store INSERT writes
# job_run_id as NULL for every caller, so the build identity goes into the detail column,
# which the store does carry. no value here is a secret.
_BUILD_ENV = ("BUILD_URL", "BUILD_NUMBER", "JOB_NAME", "GIT_COMMIT", "BRANCH_NAME",
              "NODE_NAME", "BUILD_TAG")


SUITE_PREFIX = "config_gate"


def suite_version(given: str) -> str:
    """the suite name written on every published row.

    the caller passes the library release that is running, because the gate IS the library.
    a caller that passes nothing still gets a non empty value, so no row is ever unattributable
    again.
    """
    v = (given or "").strip()
    if not v:
        return f"{SUITE_PREFIX}@unknown"
    return v if v.startswith(SUITE_PREFIX + "@") else f"{SUITE_PREFIX}@{v}"


def build_identity() -> dict:
    """the build the gate ran in, from the environment. an empty dict off a build agent."""
    return {k.lower(): os.environ[k] for k in _BUILD_ENV if os.environ.get(k)}


def publish_rows(findings: list[dict], ran: dict, mode: str) -> list[dict]:
    """the rows to write, for 1 of the 2 volume modes.

    `all` writes every row. it matches qa_ci.py exactly and it is the honest default to reach
    for, but the volume is measured and it is not small. on
    edh-enterprise-accounting-deng develop, layers c2, c3 and c4 produce 13785 rows in 1 run.
    a repository that builds 20 times a day would write 275700 rows a day, for 1 repository,
    to carry a verdict that changes on perhaps 10 of them. measured 2026-08-09.

    `failures` is the default. it writes every FAIL row, plus 1 arm row for each check that
    carries that check's PASS, FAIL and SKIP counts. no check loses its history, and the arm
    row is what tells "0 failures" apart from "the check stopped running", which is the defect
    this gate exists to catch. measured on the same run - 1409 FAIL rows plus 24 arm rows,
    against 13785 for `all`.

    a SKIP row is not written. a first run of this mode wrote them and 2304 of the 3737 rows
    were skips from layer c3, each one saying "not applicable" about 1 dataset. the count of
    them is on the arm row, and the per dataset detail stays in the build artifact
    qa-testing-framework/out/<repo>.layerc3.json. measured 2026-08-09.
    """
    if mode == "all":
        return list(findings)
    out = [f for f in findings if f.get("status") == "FAIL"]
    for name, st in sorted(ran.items()):
        out.append({"dataset": f"__arm__.{name}", "test_name": name, "status": "PASS",
                    "severity": "INFO", "layer": st.get("layer"),
                    "message": (f"the check ran and asserted {st.get('PASS', 0)} passing, "
                                f"{st.get('FAIL', 0)} failing and {st.get('SKIP', 0)} not "
                                f"applicable rows in this build"),
                    "observed_value": st.get("PASS", 0), "config_file": None})
    return out


def publish_findings(p: Profile, findings: list[dict], run_id: str) -> tuple[int, str]:
    """write every c2, c3 and c4 row to the result store. returns (rows written, reason).

    the gate NEVER fails because this failed. a build agent that holds no credential to the
    data plane is a deliberate security property, recorded in
    qa-testing-framework/52_final_state/FINAL_STATE_2026-08-08.md section 3.3, boundary E. a
    gate that turned that property into a red build would push a person to put a token on the
    agent, so every fault here degrades to 1 warning line and the exit code does not move.

    the row contract is the one qa_ci.py already uses - the same store, the same publish()
    function, the same severity, execution_point, repo and detail keys. 1 contract, so the 43
    named checks join on 1 shape and coverage stays 1 number.
    """
    try:
        from qa_publish import publish
    except Exception as e:
        return 0, (f"the result store client is not on this agent - {type(e).__name__}. the "
                   f"library must ship qa_publish.py and _q.py beside the layers")
    ident = build_identity()
    rows = [{"dataset": f.get("dataset"), "test_name": f["test_name"], "status": f["status"],
             "message": f.get("message"), "severity": f.get("severity") or "BLOCK",
             "execution_point": "pre_merge",
             "generated_by": f"qa_config_gate.py:layer{f.get('layer')}",
             "config_file": f.get("config_file"),
             "observed_value": f.get("observed_value"),
             "detail": dict(ident, layer=f.get("layer"))} for f in findings]
    try:
        n = publish(p, rows, "config_gate", run_id)
    except Exception as e:
        return 0, f"{type(e).__name__} - {str(e)[:200]}"
    if n < len(rows):
        return n, f"the store accepted {n} of {len(rows)} rows"
    return n, ""


def fail_counts(findings: list[dict]) -> dict:
    """FAIL rows per check, blocking severity only.

    the severity is read off the row, not off a list kept here. a second list would drift
    from the rule that writes it, and a check could gate under one name and not the other.
    """
    c: dict[str, int] = defaultdict(int)
    for f in findings:
        if f.get("status") == "FAIL" and f.get("severity") == "BLOCK":
            c[f["test_name"]] += 1
    return dict(sorted(c.items()))


def disarmed(base: dict, ran: dict) -> tuple[list[tuple[str, str]], str]:
    """the checks the baseline expects that this run did not perform.

    2 shapes count as disarmed, and both read as clean without this function.

    1. the check produced no row at all. the rule was deleted, renamed or switched off.
    2. the check produced only skips where it used to assert. every input stopped resolving,
       so it now says "not applicable" about the whole repository.

    the second shape needs the frozen inventory. a baseline written before this change has
    only `counts`, so the fallback watches the checks that were failing at adoption. that is a
    subset and the caller is told so, because a partial guard reported as a full one is the
    defect this whole file is about.
    """
    checks = base.get("checks")
    if checks:
        names, cover = dict(checks), "the full inventory frozen at adoption"
    else:
        names = {k: {"FAIL": v} for k, v in (base.get("counts") or {}).items()}
        cover = ("the checks that were failing at adoption. this baseline predates the arm "
                 "inventory, so a check that was passing everywhere is not watched. re-freeze "
                 "to widen it")
    out = []
    for name in sorted(names):
        now = ran.get(name)
        if not now:
            out.append((name, "produced no row in this run"))
            continue
        was = names[name] or {}
        asserted_before = int(was.get("PASS", 0)) + int(was.get("FAIL", 0))
        asserted_now = int(now.get("PASS", 0)) + int(now.get("FAIL", 0))
        if asserted_before > 0 and asserted_now == 0:
            out.append((name, f"asserted {asserted_before} things at adoption and 0 now, "
                              f"{now.get('SKIP', 0)} skipped"))
    return out, cover


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input-dir", default=".", help="the repository under test")
    ap.add_argument("--freeze", action="store_true", help="write the ratchet baseline")
    ap.add_argument("--strict", action="store_true", help="ignore the baseline")
    ap.add_argument("--rebind", action="store_true",
                    help="point an existing profile at --input-dir instead of stopping")
    # validate.py in the same stage calls the ratchet a grandfather file. 1 vocabulary for 1
    # idea, so both flag names are accepted here and both name the same file.
    ap.add_argument("--grandfather-file", default=None,
                    help="the ratchet baseline path, overriding the declaration")
    ap.add_argument("--freeze-grandfather-file", default=None,
                    help="write the ratchet baseline to this path")
    # publishing never changes a verdict, so it is off unless it is asked for. the environment
    # variable lets a pipeline step turn it on without a new argument on every call site.
    ap.add_argument("--publish", action="store_true",
                    help="write every c2, c3 and c4 row to the result store. a store that "
                         "cannot be reached is a warning, never a failed build")
    ap.add_argument("--run-id", default=None, help="the run_id to publish under")
    # every other family in the result store names the suite that produced its rows, and the
    # 9469 config_gate rows written before this argument existed all carry a NULL. a NULL there
    # means a row cannot be traced to the gate release that decided it, so 2 rows from 2
    # library versions look like 1 measurement.
    ap.add_argument("--suite-version", default=os.environ.get("QA_SUITE_VERSION", ""),
                    help="the suite that produced the rows, normally config_gate@<library tag>")
    ap.add_argument("--publish-mode", choices=["failures", "all"], default="failures",
                    help="failures writes every non-PASS row plus 1 arm row per check. all "
                         "writes every row, which is 13785 rows on the pilot repository")
    a = ap.parse_args()
    if os.environ.get("QA_PUBLISH", "").strip().lower() in ("1", "true", "yes"):
        a.publish = True

    root = Path(a.input_dir).resolve()
    d = declaration(root)
    if not d:
        print(f"no {DECL} in {root} - this repository has not adopted the config gate. "
              f"nothing is checked and nothing is blocked")
        sys.exit(0)
    layers = LAYERS + ((PARITY,) if d["parity"] else ())
    print(f"declaration {root / DECL} - repo {d['repo']}, target {d['target']}, "
          f"enforcement {d['enforcement']}, parity "
          f"{'on, rules ' + (','.join(d['parity_rules']) or 'all') if d['parity'] else 'off'}")
    if not d["parity"]:
        print("the environment parity layer c5 is off. it compares dev, tst, stg and prd to "
              "each other. turn it on with gate.parity.enabled in " + DECL)

    p = bind(root, d, a.rebind)
    # the suite version travels on every published row. it is never empty, because an empty
    # value is what this fixes, and "unknown" is a fact a reader can act on.
    p.d["suite"] = suite_version(a.suite_version)
    findings, meta, ran = run_layers(p, d["target"], layers, d["parity_rules"])
    counts = fail_counts(findings)
    asserts = sum(v["PASS"] + v["FAIL"] for v in ran.values())
    print(f"arms - {len(ran)} check(s) ran and asserted {asserts} things")
    freeze_to = a.freeze_grandfather_file
    named = freeze_to or a.grandfather_file or d["baseline"]
    bf = Path(named) if Path(named).is_absolute() else root / named

    if a.freeze or freeze_to:
        bf.parent.mkdir(parents=True, exist_ok=True)
        bf.write_text(json.dumps(
            {"repo": d["repo"], "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
             "why": "counts measured at adoption. a change is gated on exceeding these. never "
                    "regenerate this from the run being judged. `checks` records what ran, so "
                    "a check that later stops running fails the gate instead of vanishing.",
             "counts": counts, "checks": ran, "meta": meta}, indent=1), encoding="utf-8")
        print(f"\nfrozen baseline -> {bf}")
        print(f"  {len(counts)} check(s) failing, {len(ran)} check(s) armed")
        sys.exit(0)

    if a.strict:
        base, frozen = {}, {}
        print("\nstrict mode - the baseline is ignored, any blocking failure stops the change")
    elif not bf.exists():
        # the declaration names a ratchet that is not there. treating that as an empty
        # baseline silently swaps the gate for a stricter one, and hides a broken adoption.
        print(f"\nthe declaration names a baseline at {bf} and it is not there. that is a "
              f"broken adoption. freeze one with --freeze and commit it")
        sys.exit(2)
    else:
        frozen = json.loads(bf.read_text(encoding="utf-8"))
        base = frozen["counts"]

    # a disarmed check is judged before a count, because a count taken from a gate that lost a
    # check is not evidence about the repository. strict mode has no inventory to compare, so
    # it is exempt.
    if not a.strict:
        gone, cover = disarmed(frozen, ran)
        if gone:
            print("\n" + "=" * 78)
            print("CONFIG GATE CANNOT BE TRUSTED - a check the baseline expects did not run")
            for name, why in gone:
                print(f"  {name:34s} {why}")
            print("this is not a clean repository and it is not a regression in the repository. "
                  "a check the baseline was measured with has stopped reporting, so this run "
                  "says nothing about the configs that check covers.")
            print(f"watched - {cover}")
            print("fix the check, or re-freeze the baseline on purpose and say why in the "
                  "commit. owner - the platform team.")
            print("=" * 78)
            sys.exit(2)

    regressions = {k: (v, base.get(k, 0)) for k, v in counts.items() if v > base.get(k, 0)}
    print("\n" + "=" * 78)
    if regressions:
        print("CONFIG GATE FAIL - a check regressed above its committed baseline")
        for k, (now, was) in sorted(regressions.items()):
            print(f"  {k:34s} {was} -> {now}")
            for f in findings:
                if f["test_name"] == k and f["status"] == "FAIL":
                    print(f"      {f.get('config_file') or f.get('dataset')}")
                    print(f"      {f['message']}")
    else:
        print("CONFIG GATE PASS - no blocking check is worse than its committed baseline")
        for k, v in sorted(counts.items()):
            print(f"  {k:34s} {v} failing, baseline {base.get(k, 0)} - carried, not new")
        clean = sorted(k for k in ran if k not in counts)
        for k in clean:
            print(f"  {k:34s} armed and clean")
    print("=" * 78)

    # publish AFTER the verdict and BEFORE the exit, so a failing build lands its rows too.
    # 21 of the 43 named checks already carry history and layers c2, c3 and c4 carry none,
    # because the gate only ever printed to a build console that rotates.
    if a.publish:
        run_id = a.run_id or f"cfg_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
        rows = publish_rows(findings, ran, a.publish_mode)
        n, why = publish_findings(p, rows, run_id)
        if why:
            print(f"WARNING - the result store took {n} of {len(rows)} rows. {why}")
            print(f"the verdict above stands and the build is not changed by this. the rows "
                  f"are in {p.out('layerc2.json').parent} on this agent. owner - harsh kumar")
        else:
            print(f"published {n} rows to {p.store} as run_id {run_id}, "
                  f"mode {a.publish_mode}")

    if regressions and d["enforcement"] != "block":
        print(f"enforcement is {d['enforcement']} in {DECL} - the regression is reported and "
              f"the build continues. flip it to block once the repository is clean")
        sys.exit(0)
    sys.exit(1 if regressions else 0)


if __name__ == "__main__":
    main()
