#!/usr/bin/env python3
"""Prove the exit contract of validate.py, by running it.

Every case builds a throwaway repository, runs the real validator against it, and asserts BOTH
the exit code and what the message says. The 2 have to agree. Defect 9 was exactly the case
where they did not - the run printed "Quality gate FAILED" and exited 0 on every build of every
repository that had not armed.

A check does not count as present until it has been proved to fail. So run this file with
--prove-it-fails to see each case break against a deliberately wrong expectation.

usage
    python resources/quality/validate_exit_selftest.py
    python resources/quality/validate_exit_selftest.py --prove-it-fails

owner - harsh kumar. 2026-08-07.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
VALIDATOR = HERE / "validate.py"


def build_repo(root, dirty):
    """Write a throwaway repository. dirty=True gives it 1 HIGH severity issue.

    The issue is a file naming violation, rule databricks:file-naming-convention, severity HIGH.
    It needs no linter and no schema, so this control does not depend on sqlfluff being present.
    """
    res = root / "resources"
    res.mkdir(parents=True, exist_ok=True)
    # A file with no "resources" key is skipped by the schema pass, so the only thing that can
    # fail here is the file name. That keeps the fixture honest - the dirty repository differs
    # from the clean one by 1 rule and by nothing else.
    name = "Bad Name.yml" if dirty else "good_name.yml"
    (res / name).write_text("bundle:\n  name: fixture\n", encoding="utf-8")
    return root


def run(root, *extra):
    # The validator prints box-drawing characters and emoji. A Windows console defaults to
    # cp1252 and the child dies on the first heading, which has nothing to do with the exit
    # contract under test. Force utf-8 on the child so this control measures what it claims to.
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    r = subprocess.run(
        [sys.executable, str(VALIDATOR), "--input-dir", str(root),
         "--output", str(root / "sonar-issues.json"), *extra],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
    )
    return r.returncode, r.stdout + r.stderr


def case_not_armed_dirty(tmp):
    """A repository with a HIGH issue and no ratchet. It reports, it does not decide."""
    root = build_repo(tmp / "a", dirty=True)
    code, out = run(root)
    return [
        ("not armed, dirty - exit 0", code == 0, f"exit {code}"),
        ("not armed, dirty - says NOT ARMED", "NOT ARMED" in out, "message missing"),
        ("not armed, dirty - never says FAILED", "FAILED" not in out,
         "the message claims a failure it does not cause"),
        ("not armed, dirty - names the count", "NOT ARMED - 1 issue(s)" in out, "count missing"),
        ("not armed, dirty - says how to arm", "quality_ratchet_file" in out, "no arming pointer"),
    ]


def case_not_armed_clean(tmp):
    """A clean repository with no ratchet. It passes and it says so."""
    root = build_repo(tmp / "b", dirty=False)
    code, out = run(root)
    return [
        ("not armed, clean - exit 0", code == 0, f"exit {code}"),
        ("not armed, clean - says PASSED", "Quality gate PASSED" in out, "message missing"),
        ("not armed, clean - never says NOT ARMED", "NOT ARMED" not in out, "wrong message"),
    ]


def case_armed_no_regression(tmp):
    """Armed, and every issue is inside the frozen baseline. It passes."""
    root = build_repo(tmp / "c", dirty=True)
    bl = root / "ratchet.json"
    run(root, "--freeze-grandfather-file", str(bl))
    code, out = run(root, "--grandfather-file", str(bl))
    return [
        ("armed, carried - exit 0", code == 0, f"exit {code}"),
        ("armed, carried - says PASSED", "Quality gate PASSED" in out, "message missing"),
        ("armed, carried - baseline file exists", bl.exists(), "freeze wrote nothing"),
    ]


def case_armed_regression(tmp):
    """Armed, and a NEW issue appears above the baseline. It fails, and it says FAILED."""
    root = build_repo(tmp / "d", dirty=True)
    bl = root / "ratchet.json"
    run(root, "--freeze-grandfather-file", str(bl))
    (root / "resources" / "Another Bad.yml").write_text("bundle:\n  name: two\n", encoding="utf-8")
    code, out = run(root, "--grandfather-file", str(bl))
    return [
        ("armed, regression - exit 1", code == 1, f"exit {code}"),
        ("armed, regression - says FAILED", "Quality gate FAILED" in out, "message missing"),
        ("armed, regression - says net-new", "net-new" in out, "does not name what is new"),
    ]


def case_freeze_and_judge_rejected(tmp):
    """A run that refreezes its own baseline can never fail, so the validator rejects it."""
    root = build_repo(tmp / "e", dirty=True)
    bl = root / "ratchet.json"
    code, out = run(root, "--grandfather-file", str(bl), "--freeze-grandfather-file", str(bl))
    return [
        ("freeze plus judge - rejected", code != 0, f"exit {code}"),
        ("freeze plus judge - says why", "mutually exclusive" in out, "no reason given"),
    ]


OW_RULE = "databricks:overwrite-switch-plain-copy"
OW_CFG = "config/silver/global_yield_consolidation.json"


def git_fixture(root, *args):
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)


def build_switch_repo(root, new_transforms, old_strategy="type1", commit_base=True):
    """Clean resources plus 1 framework config. Commit it as old_strategy, then rewrite it as
    overwrite with new_transforms (rf360 consolidation 07/Oct - plant string copied into int column)."""
    import json
    build_repo(root, dirty=False)
    cfg = root / OW_CFG
    cfg.parent.mkdir(parents=True, exist_ok=True)
    base = {"target_table": "global_yield_consolidation", "target_schema": "silver_rf360",
            "source_tables": [{"name": "consolidation", "schema": "bronze_rffe"}],
            "transformations": [{"type": "copy", "source_column": "Plant", "target_column": "plant_number"}]}
    git_fixture(root, "init", "-q")
    git_fixture(root, "config", "user.email", "fixture@example.com")
    git_fixture(root, "config", "user.name", "fixture")
    if commit_base:
        cfg.write_text(json.dumps({"mapping": dict(base, merge_strategy=old_strategy)}), encoding="utf-8")
        git_fixture(root, "add", "-A")
        git_fixture(root, "commit", "-q", "-m", "base")
    cfg.write_text(json.dumps({"mapping": dict(base, merge_strategy="overwrite", transformations=new_transforms)},
                              indent=1), encoding="utf-8")
    git_fixture(root, "add", "-A")
    git_fixture(root, "commit", "-q", "-m", "switch")
    return root


PLAIN = [{"type": "copy", "source_column": "Plant", "target_column": "plant_number"}]
CAST = [{"type": "copy", "source_column": "Plant", "target_column": "plant_number", "target_data_type": "int"}]


def case_ow_off_by_default(tmp):
    """Switch with a plain copy, no flag. The rule is absent from the report, so the build is unchanged."""
    root = build_switch_repo(tmp / "o1", PLAIN)
    code, out = run(root)
    rules, issues = report_rules(root)
    return [
        ("overwrite switch off - exit 0", code == 0, f"exit {code}"),
        ("overwrite switch off - no section printed", "Overwrite Switch" not in out, "ran without the flag"),
        ("overwrite switch off - rule absent from report", OW_RULE not in rules, "report changed for a repo that opted in to nothing"),
        ("overwrite switch off - says PASSED", "Quality gate PASSED" in out, "message missing"),
    ]


def case_ow_switch_plain(tmp):
    """Flag on, type1 -> overwrite with a plain copy. Blocks without a ratchet - config/ is outside
    sonar.sources, so a report-only issue would never reach the gate (poc build 2, 15/Oct)."""
    root = build_switch_repo(tmp / "o2", PLAIN)
    code, out = run(root, "--overwrite-switch-base", "HEAD~1")
    rules, issues = report_rules(root)
    return [
        ("overwrite switch plain - exit 1 not armed", code == 1, f"exit {code}"),
        ("overwrite switch plain - 1 issue", issues.count(OW_RULE) == 1, f"issues {issues}"),
        ("overwrite switch plain - names column", "plant_number" in out, "column not named"),
        ("overwrite switch plain - says FAILED", "Quality gate FAILED - 1 config(s) switch to overwrite" in out, "message missing"),
    ]


def case_ow_switch_type2(tmp):
    """Flag on, type2 -> overwrite with a plain copy is the same risk."""
    root = build_switch_repo(tmp / "o3", PLAIN, old_strategy="type2")
    run(root, "--overwrite-switch-base", "HEAD~1")
    _, issues = report_rules(root)
    return [("overwrite switch from type2 - 1 issue", issues.count(OW_RULE) == 1, f"issues {issues}")]


def case_ow_switch_cast(tmp):
    """Flag on, switch where every copy carries target_data_type. Clean."""
    root = build_switch_repo(tmp / "o4", CAST)
    code, out = run(root, "--overwrite-switch-base", "HEAD~1")
    return [
        ("overwrite switch cast - exit 0", code == 0, f"exit {code}"),
        ("overwrite switch cast - says PASSED", "Quality gate PASSED" in out, "message missing"),
    ]


def case_ow_not_a_switch(tmp):
    """Flag on, config already overwrite at base, or new config. Nothing switched, clean."""
    a = build_switch_repo(tmp / "o5", PLAIN, old_strategy="overwrite")
    _, out_a = run(a, "--overwrite-switch-base", "HEAD~1")
    b = build_switch_repo(tmp / "o6", PLAIN, commit_base=False)
    git_fixture(b, "commit", "-q", "--allow-empty", "-m", "later")
    _, out_b = run(b, "--overwrite-switch-base", "HEAD~1")
    return [
        ("overwrite at base - clean", "Quality gate PASSED" in out_a, "flagged a config that did not switch"),
        ("new overwrite config - clean", "Quality gate PASSED" in out_b, "flagged a new config"),
    ]


def case_ow_base_missing(tmp):
    """Flag on, base ref not in checkout. Says not checked, adds no issue, never fails."""
    root = build_switch_repo(tmp / "o7", PLAIN)
    code, out = run(root, "--overwrite-switch-base", "origin/no-such-branch")
    _, issues = report_rules(root)
    return [
        ("overwrite base missing - exit 0", code == 0, f"exit {code}"),
        ("overwrite base missing - says NOT checked", "overwrite switch NOT checked" in out, "silent skip"),
        ("overwrite base missing - no issue", OW_RULE not in issues, f"issues {issues}"),
    ]


def case_ow_armed_regression(tmp):
    """Armed on a clean history, then a plain-copy switch lands. The gate fails."""
    root = build_switch_repo(tmp / "o8", CAST)
    bl = root / "ratchet.json"
    run(root, "--overwrite-switch-base", "HEAD~1", "--freeze-grandfather-file", str(bl))
    build_switch_repo(tmp / "o9", PLAIN)
    import shutil
    shutil.copy(bl, tmp / "o9" / "ratchet.json")
    code, out = run(tmp / "o9", "--overwrite-switch-base", "HEAD~1", "--grandfather-file", str(tmp / "o9" / "ratchet.json"))
    return [
        ("overwrite armed regression - exit 1", code == 1, f"exit {code}"),
        ("overwrite armed regression - says FAILED", "Quality gate FAILED" in out, "message missing"),
    ]


def report_rules(root):
    import json
    rep = json.loads((root / "sonar-issues.json").read_text(encoding="utf-8"))
    return [r["id"] for r in rep["rules"]], [i["ruleId"] for i in rep["issues"]]


CASES = [
    case_ow_off_by_default,
    case_ow_switch_plain,
    case_ow_switch_type2,
    case_ow_switch_cast,
    case_ow_not_a_switch,
    case_ow_base_missing,
    case_ow_armed_regression,
    case_not_armed_dirty,
    case_not_armed_clean,
    case_armed_no_regression,
    case_armed_regression,
    case_freeze_and_judge_rejected,
]


def main():
    invert = "--prove-it-fails" in sys.argv
    results = []
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        for case in CASES:
            results.extend(case(tmp))

    if invert:
        results = [(n, not ok, why) for n, ok, why in results]
        print("INVERTED - every assertion is negated. every case below MUST fail.\n")

    bad = [(n, why) for n, ok, why in results if not ok]
    for name, ok, why in results:
        print(f"  {'pass' if ok else 'FAIL'}  {name}" + ("" if ok else f"  - {why}"))
    print(f"\n{len(results) - len(bad)} of {len(results)} assertions pass.")

    if invert:
        print("expected 0 of %d to pass." % len(results))
        sys.exit(0 if len(bad) == len(results) else 1)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
