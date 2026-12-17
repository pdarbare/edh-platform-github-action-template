"""prove c5_r6_include_covers_resources fails as well as passes.

the estate's dominant defect is a control that runs, prints a pass, and cannot fail. so this
rule does not count as present until this file makes it FAIL on a bundle that holds the defect
and PASS on a bundle that does not.

the defect the rule catches. databricks.yml holds a list of include globs. the Databricks
command line tool reads databricks.yml, then only the files those globs match. a yaml file that
declares resources and that no glob matches is dead. every job, tag and permission in it is
absent from all 4 targets at once, so no rule that compares 1 target with another can see the
loss.

the red case copies the real shape of edh-enterprise-federated-deng, measured 2026-08-08. the
include list is the single glob resources/*/*.yml, so resources/tags.yml and
resources/notification.yml at the top of resources are never read, 42 tag values are dead and
21 jobs lose the JobOwner tag. the audit is nonprod-refresh/W-I_PARITY_GATE_BUILD.md.

each case builds a throwaway bundle, runs the real rule through qa_c5.audit, and asserts the
status of every row and the file each row names. a case that asserts the status alone would
still pass if the rule named the wrong file.

    python qa_c5_include_selftest.py

owner - harsh kumar. 2026-08-09.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import qa_c5  # noqa: E402
from qa_repo import Profile  # noqa: E402

RULE = "c5_r6_include_covers_resources"
REPO = "zz_c5_include_selftest"

JOB = """resources:
  jobs:
    job_a:
      name: job_a
      tasks:
        - task_key: t1
"""

TAGS = """resources:
  jobs:
    job_a:
      tags:
        JobOwner: a.team
"""

ROOT_YML = """bundle:
  name: selftest
{include}
targets:
  dev:
    default: true
  tst: {{}}
  stg: {{}}
  prd: {{}}
"""


def build(root: Path, globs, top_level_files: bool) -> None:
    """write 1 throwaway bundle.

    globs None leaves the include key out of databricks.yml altogether.
    top_level_files puts 2 resource files directly under resources, 1 level above the
    resources/<domain>/ folder the single glob reaches.
    """
    (root / "resources" / "bom").mkdir(parents=True, exist_ok=True)
    (root / "resources" / "bom" / "job_a.yml").write_text(JOB, encoding="utf-8")
    if top_level_files:
        (root / "resources" / "tags.yml").write_text(TAGS, encoding="utf-8")
        (root / "resources" / "notification.yml").write_text(TAGS, encoding="utf-8")
    if globs is None:
        inc = ""
    else:
        inc = "include:\n" + "".join("  - %s\n" % g for g in globs)
    (root / "databricks.yml").write_text(ROOT_YML.format(include=inc), encoding="utf-8")


def rows_for(root: Path) -> list[dict]:
    """bind a throwaway profile at root and run the rule through the real audit."""
    prof = HERE / "profiles" / ("%s.json" % REPO)
    prof.parent.mkdir(parents=True, exist_ok=True)
    prof.write_text(json.dumps({"repo": REPO,
                                "local_path": str(root).replace("\\", "/"),
                                "target": "dev"}, indent=1), encoding="utf-8")
    try:
        rows = qa_c5.audit(Profile.load(REPO), rules=(RULE,))
    finally:
        prof.unlink(missing_ok=True)
    return [r for r in rows if r["test_name"] == RULE]


# name, the include globs, a resource file sits at the top of resources, the expected verdict,
# the files the rule must name
CASES = [
    ("red, the federated shape, 1 glob 2 levels deep",
     ["resources/*/*.yml"], True, "FAIL",
     ["resources/notification.yml", "resources/tags.yml"]),
    ("red, databricks.yml declares no include key",
     None, True, "FAIL", []),
    ("green, 2 globs reach both levels",
     ["resources/*.yml", "resources/*/*.yml"], True, "PASS", []),
    ("green, 1 glob and no resource file above it",
     ["resources/*/*.yml"], False, "PASS", []),
]


def main() -> int:
    bad = 0
    for name, globs, top, want_status, want_files in CASES:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            build(root, globs, top)
            rows = rows_for(root)
        got_status = sorted({r["status"] for r in rows}) or ["no row"]
        got_files = sorted(r["dataset"].split("/", 1)[1] for r in rows
                           if r["status"] == "FAIL" and "/" in r["dataset"])
        ok = (got_status == [want_status]
              and (not want_files or got_files == sorted(want_files))
              and all(r["severity"] == "BLOCK" for r in rows)
              and bool(rows))
        # a FAIL row must carry a message that names the file, or the build owner cannot act.
        for r in rows:
            if r["status"] == "FAIL" and len(r["message"]) < 40:
                ok = False
        print("%-4s %-48s want %-4s got %s %s" % ("ok" if ok else "FAIL", name, want_status,
                                                  got_status, got_files))
        if not ok:
            bad += 1

    print()
    print("%d of %d cases agree" % (len(CASES) - bad, len(CASES)))
    if bad:
        print("the include glob rule does not behave as the cases require")
        return 1
    print("the rule is proved in both directions - it fails on a dead resource file and it "
          "passes when every resource file is reached")
    return 0


if __name__ == "__main__":
    sys.exit(main())
