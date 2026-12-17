"""prove that the config gate stops when a check the baseline expects stops running.

why this file exists. the gate used to compare the current failure counts against the frozen
baseline and nothing else. a check that stops running produces no count, so it could not exceed
its baseline, and it was not printed either. the build went green because the check was gone.
that is the defect the gate exists to catch, one level up.

the fix records the checks that ran at adoption and fails when one stops reporting. a guard
against a dead check that is not itself proved to fail is the same defect a third level up, so
this file runs the guard against a harness with a check deliberately removed.

    python qa_gate_disarm_selftest.py                  6 cases, exit 1 on any failure
    python qa_gate_disarm_selftest.py --prove-it-fails the guard is disabled and the 3 cases
                                                       that caught a dead check must stop
                                                       catching it

how it works. the whole `qa/` directory is copied to a scratch tree, because the gate runs each
layer as a subprocess and an in-process patch would not reach it. 1 rule is then neutralised in
the scratch copy, the same way a library change would remove it.

case 5 asserts a LIMIT rather than a success. a baseline frozen before this change carries no
inventory, so the fallback watches only the checks that were failing at adoption. a check that
was passing everywhere is not watched. that is asserted here so the limit is proved and not
merely claimed, and it is why the console names its own cover.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import qa_c2_c3_selftest as fx  # noqa: E402

PY = sys.executable
FIXTURE = "zz_disarm_selftest"
NO_OP = ('def _dead_emit(*a, **k):\n'
         '    # stands in for a library change that removes a check\n'
         '    return None\n\n\ndef main():')


def scratch_qa(dst: Path) -> Path:
    """a runnable copy of the harness, so a rule can be removed without touching the real one."""
    qa = dst / "qa"
    shutil.copytree(HERE, qa, ignore=shutil.ignore_patterns(
        "__pycache__", "profiles", "_out", "*.pyc"))
    return qa


def kill_check(qa: Path, rule: str) -> None:
    """remove a rule, the way a library change would."""
    f = qa / "qa_c2.py"
    s = f.read_text(encoding="utf-8")
    n = s.count(f'emit("{rule}"')
    if not n:
        raise SystemExit(f"the self test cannot remove {rule} - no emit call names it")
    s = s.replace(f'emit("{rule}"', f'_dead_emit("{rule}"').replace("def main():", NO_OP, 1)
    f.write_text(s, encoding="utf-8")


def skip_check(qa: Path, rule: str) -> None:
    """leave a rule running and make every row not-applicable, the way a lost input would."""
    f = qa / "qa_c2.py"
    s = f.read_text(encoding="utf-8")
    old = '        rows.append({"test_name": name, "dataset": dataset,'
    new = (f'        if name == "{rule}":\n'
           f'            skip = True\n' + old)
    if old not in s:
        raise SystemExit("the self test cannot find the emit body in qa_c2.py")
    f.write_text(s.replace(old, new, 1), encoding="utf-8")


def unguard(qa: Path) -> None:
    """switch the disarm guard off, so --prove-it-fails can require the catches to stop."""
    f = qa / "qa_config_gate.py"
    s = f.read_text(encoding="utf-8")
    old = "        gone, cover = disarmed(frozen, ran)\n        if gone:"
    if old not in s:
        raise SystemExit("the self test cannot find the disarm guard in qa_config_gate.py")
    f.write_text(s.replace(old, old + "\n            pass\n        if False:", 1),
                 encoding="utf-8")


def run_gate(qa: Path, repo: Path) -> tuple[int, str]:
    r = subprocess.run([PY, "qa_config_gate.py", "--input-dir", str(repo), "--rebind"],
                       cwd=str(qa), capture_output=True, text=True, timeout=900)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def freeze(qa: Path, repo: Path) -> dict:
    r = subprocess.run([PY, "qa_config_gate.py", "--input-dir", str(repo), "--rebind",
                        "--freeze"], cwd=str(qa), capture_output=True, text=True, timeout=900)
    bf = repo / "tests/qa/qa_baseline.json"
    if r.returncode or not bf.exists():
        raise SystemExit(f"the self test could not freeze a baseline - {r.stdout[-800:]}")
    return json.loads(bf.read_text(encoding="utf-8"))


def build_repo(dst: Path) -> Path:
    """1 fixture repository that fails 1 rule, so the fallback has something to watch."""
    p = fx.build(FIXTURE, {"primary_key": []})
    repo = dst / "repo"
    shutil.copytree(p.path, repo)
    (repo / "tests/qa").mkdir(parents=True, exist_ok=True)
    (repo / "tests/qa/qa_gate.yml").write_text(
        f"gate:\n  repo: {FIXTURE}\n  target: dev\n  enforcement: block\n"
        f"  baseline: tests/qa/qa_baseline.json\n", encoding="utf-8")
    return repo


def strip_inventory(repo: Path) -> None:
    """turn the baseline back into the shape a repository committed before this change."""
    bf = repo / "tests/qa/qa_baseline.json"
    d = json.loads(bf.read_text(encoding="utf-8"))
    d.pop("checks", None)
    bf.write_text(json.dumps(d, indent=1), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prove-it-fails", action="store_true",
                    help="disable the guard and require the 3 catching cases to stop catching")
    ap.add_argument("--keep", action="store_true", help="leave the scratch tree on disk")
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="qa_disarm_"))
    print(f"the scratch root is {tmp}")
    failures: list[str] = []

    try:
        base_qa = scratch_qa(tmp / "base")
        repo = build_repo(tmp)
        frozen = freeze(base_qa, repo)
        counts, checks = frozen["counts"], frozen["checks"]
        if not counts:
            raise SystemExit("the fixture failed no rule, so the fallback has nothing to watch")
        failing = sorted(counts)[0]
        clean = sorted(set(checks) - set(counts) - {failing})
        clean = next((c for c in clean if c.startswith("c2_")), None)
        if not clean:
            raise SystemExit("the fixture armed no passing c2 rule, so case 5 cannot run")
        print(f"the fixture arms {len(checks)} check(s), {len(counts)} failing. "
              f"a failing rule is {failing}, a passing rule is {clean}")

        # each case - a label, how the harness is broken, whether the baseline keeps its
        # inventory, the exit code wanted, and the text the console must carry.
        cases = [
            ("a clean run against its own baseline", None, None, True, 0, "CONFIG GATE PASS"),
            ("a failing check is removed", "kill", failing, True, 2, failing),
            ("a check runs but only skips", "skip", failing, True, 2, "0 now"),
            ("a failing check is removed, baseline has no inventory",
             "kill", failing, False, 2, failing),
            ("a passing check is removed, baseline has no inventory - the known limit",
             "kill", clean, False, 0, "CONFIG GATE PASS"),
            ("the repository has not adopted", "unadopt", None, True, 0, "has not adopted"),
        ]
        # --prove-it-fails only makes a claim about the cases the guard is supposed to catch.
        catches = {1, 2, 3}

        for i, (label, how, rule, keep_inv, want_rc, want_txt) in enumerate(cases):
            if a.prove_it_fails and i not in catches:
                continue
            qa = scratch_qa(tmp / f"case{i}")
            r = tmp / f"repo{i}"
            shutil.copytree(repo, r)
            if not keep_inv:
                strip_inventory(r)
            if how == "kill":
                kill_check(qa, rule)
            elif how == "skip":
                skip_check(qa, rule)
            elif how == "unadopt":
                (r / "tests/qa/qa_gate.yml").unlink()
            if a.prove_it_fails:
                unguard(qa)
                want_rc, want_txt = 0, "CONFIG GATE PASS"

            rc, out = run_gate(qa, r)
            ok = rc == want_rc and want_txt in out
            print(f"  {'ok  ' if ok else 'BAD '} {label} - want exit {want_rc} and "
                  f"'{want_txt}', got exit {rc}")
            if not ok:
                failures.append(f"{label} - want exit {want_rc} and '{want_txt}', got exit "
                                f"{rc}. {out[-400:]}")

        n = len(catches) if a.prove_it_fails else len(cases)
        print()
        if failures:
            print(f"BAD - {len(failures)} of {n} case(s) did not behave as required")
            for f in failures:
                print(f"  {f}")
            if a.prove_it_fails:
                print("the guard was disabled and a case still caught the dead check. the exit "
                      "2 therefore does not come from the guard, so the guard is not proved")
            return 1
        if a.prove_it_fails:
            print(f"PASS - the guard is off and all {n} catching case(s) stopped catching. the "
                  f"exit 2 in the normal run comes from this guard and from nothing else")
        else:
            print(f"PASS - all {n} case(s) behaved as required")
        return 0
    finally:
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            print(f"the scratch tree is kept at {tmp}")


if __name__ == "__main__":
    sys.exit(main())
