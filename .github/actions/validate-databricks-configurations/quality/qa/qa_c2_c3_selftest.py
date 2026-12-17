"""the per rule test for C2 and C3. 1 built repository per case, no workspace, no network.

verdict - every rule is proved twice. 1 case holds the defect and the rule must FAIL. 1 case
holds the correct form and the same rule must PASS or be marked not applicable. a rule that
only ever fails is not a rule, it is a constant, and a rule that only ever passes is worse.

the fixture is built on disk, not mocked. each case writes a small but real deng shaped
repository - databricks.yml, resources/*.yml, config/silver/*.json and src/sql/*.sql - then
the test builds the bundle inventory with acct_dab_inventory.py and calls the same audit()
function the gate calls. nothing is stubbed, so the test exercises the real name ladder.

no business data is used. every value in every fixture is invented for the test.

    python qa_c2_c3_selftest.py
    python qa_c2_c3_selftest.py --keep     # leave the built repositories on disk

exit 0 when every case holds. exit 1 when a case fails. exit 2 when the test itself could
not run, for example when the bundle inventory could not be built.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
ROOT = Path(tempfile.mkdtemp(prefix="qa_c2_c3_selftest_"))
ORG = "qcom-it-627"

# the fixture root must be in place before qa_repo reads the environment, because ALL_REPOS
# is resolved once at import time.
os.environ["QA_ALL_REPOS"] = str(ROOT)
sys.path.insert(0, str(HERE))

import qa_c2  # noqa: E402
import qa_c3  # noqa: E402
from qa_repo import Profile  # noqa: E402

PY = sys.executable

DATABRICKS_YML = """\
bundle:
  name: zz_selftest

include:
  - resources/*.yml

variables:
  env:
    description: environment
    default: dev

targets:
  dev:
    default: true
    variables:
      env: dev
  tst:
    variables:
      env: tst
  sbx:
    variables:
      env: dev
"""


# ------------------------------------------------------------------ the fixture
def config_entry(o: dict) -> dict:
    """1 silver mapping entry. every option of the test changes 1 field of it."""
    src = {
        "schema": o.get("source_schema", "silver_framework"),
        "name": "orders_v",
        "catalog": o.get("catalog", "enterprise"),
        "copy_columns": ["order_id", "amount", "created_ts"],
    }
    if o.get("ghost_source_column"):
        src["copy_columns"] = src["copy_columns"] + ["ghost_column"]
    if o.get("tz") == "bare":
        src["where_clause"] = "date(last_update_date) >= '2026-01-01'"
    if o.get("tz") == "wrapped":
        src["where_clause"] = ("date(from_utc_timestamp(last_update_date, "
                               "'America/Los_Angeles')) >= '2026-01-01'")
    e = {
        "name": "orders",
        "source_tables": [src],
        "target_catalog": "enterprise_{env}",
        "target_schema": "silver_selftest",
        "target_table": "orders",
        "primary_key": o.get("primary_key", ["order_id"]),
        "merge_strategy": o.get("merge_strategy", "merge"),
        "transformations": [],
    }
    if o.get("failure_strategy"):
        e["execution_strategy"] = {"is_synchronous": True, "is_incremental": True,
                                   "failure_strategy": o["failure_strategy"]}
    if o.get("identity_key_column"):
        e["identity_key_column"] = o["identity_key_column"]
    if o.get("is_immutable_event_stream"):
        e["is_immutable_event_stream"] = True
    if o.get("column_not_in_ddl"):
        e["transformations"] = [{"target_column": o["column_not_in_ddl"],
                                 "expression": "literal"}]
    return e


DDL = """\
create table if not exists enterprise_${var.env}.silver_selftest.orders (
  order_id string not null,
  amount decimal(18,2),
  created_ts timestamp
);
"""

VIEW_PLAIN = """\
create or replace view enterprise_${var.env}.silver_framework.orders_v as
select order_id, amount, created_ts
from enterprise_${var.env}.bronze_selftest.orders_raw;
"""

# the 2 ddl files of the deploy order case. the runner sorts on the digits in the name, so the
# file that alters the table must sort AFTER the file that creates it.
DDL_CREATE_LATE = """\
create table if not exists enterprise_${var.env}.silver_selftest.contract_action (
  contract_action_id string not null,
  amount decimal(18,2)
);
"""

DDL_TAG = """\
alter table enterprise_${var.env}.silver_selftest.contract_action
    set tags ('business_domain' = 'selftest');
"""

VIEW_WINDOW = """\
create or replace view enterprise_${var.env}.silver_framework.orders_v as
select order_id, amount, created_ts
from (
  select order_id, amount, created_ts,
         row_number() over (partition by order_id order by created_ts desc) as rn
  from enterprise_${var.env}.bronze_selftest.orders_raw
) t;
"""

LOAD_TASK = """\
        - task_key: task_load_orders
          notebook_task:
            notebook_path: ../src/notebooks/generic_pipeline.ipynb
            base_parameters:
              config_path: ../../config/silver/{config}.json
              target_catalog: enterprise_${{var.env}}
              target_schema: silver_selftest
              lookup_catalog: enterprise_${{var.env}}
              lookup_schema: silver_lookup
            source: WORKSPACE
"""

CREATE_TASK = """\
        - task_key: task_create_orders_v
          notebook_task:
            notebook_path: ../src/notebooks/ddl.ipynb
            base_parameters:
              sql_script_path: ${workspace.root_path}/files/src/sql/orders_v.sql
            source: WORKSPACE
"""

SCHEDULE = """\
      schedule:
        quartz_cron_expression: 0 0 6 * * ?
        timezone_id: America/Los_Angeles
"""


def resources_yml(shape: str, config: str = "orders") -> str:
    """the job graph. 4 shapes, 1 per deploy order case."""
    load = LOAD_TASK.format(config=config)
    if shape == "edge":
        # the correct form. 1 job, and the load waits for the task that creates the view.
        dep = "          depends_on:\n            - task_key: task_create_orders_v\n"
        return ("resources:\n  jobs:\n    job_selftest_orders_silver:\n"
                "      name: job_selftest_orders_silver\n" + SCHEDULE +
                "      tasks:\n" + CREATE_TASK + load + dep)
    if shape == "no_edge":
        # 1 job, both tasks scheduled, and no declared dependency between them.
        return ("resources:\n  jobs:\n    job_selftest_orders_silver:\n"
                "      name: job_selftest_orders_silver\n" + SCHEDULE +
                "      tasks:\n" + CREATE_TASK + load)
    if shape == "manual_producer":
        # the incident shape. the creating job carries no schedule, the load job does, and
        # no edge joins them.
        return ("resources:\n  jobs:\n    job_selftest_orders_ddl:\n"
                "      name: job_selftest_orders_ddl\n"
                "      tasks:\n" + CREATE_TASK +
                "    job_selftest_orders_silver:\n"
                "      name: job_selftest_orders_silver\n" + SCHEDULE +
                "      tasks:\n" + load)
    if shape == "missing_config":
        return ("resources:\n  jobs:\n    job_selftest_orders_silver:\n"
                "      name: job_selftest_orders_silver\n" + SCHEDULE +
                "      tasks:\n" + CREATE_TASK + LOAD_TASK.format(config="absent"))
    raise ValueError(f"unknown job shape {shape}")


def build(name: str, o: dict) -> Profile:
    """write 1 fixture repository and return its profile."""
    root = ROOT / ORG / name
    if root.exists():
        shutil.rmtree(root)
    (root / "config/silver").mkdir(parents=True)
    (root / "resources").mkdir(parents=True)
    (root / "src/sql").mkdir(parents=True)

    (root / "databricks.yml").write_text(DATABRICKS_YML, encoding="utf-8")
    (root / "config/silver/orders.json").write_text(
        json.dumps({"silver_mapping": [config_entry(o)]}, indent=1), encoding="utf-8")
    if not o.get("drop_ddl"):
        (root / "src/sql/orders_ddl.sql").write_text(DDL, encoding="utf-8")
    (root / "src/sql/orders_v.sql").write_text(
        VIEW_WINDOW if o.get("window_view") else VIEW_PLAIN, encoding="utf-8")
    # the deploy order case. "late" puts the create in the file that runs second, which is the
    # incident. "early" puts it in the file that runs first, which is the correct form.
    if o.get("ddl_order") == "late":
        (root / "src/sql/20_contract_action_tagging.sql").write_text(DDL_TAG, encoding="utf-8")
        (root / "src/sql/21_contract_action.sql").write_text(DDL_CREATE_LATE, encoding="utf-8")
    if o.get("ddl_order") == "early":
        (root / "src/sql/20_contract_action.sql").write_text(DDL_CREATE_LATE, encoding="utf-8")
        (root / "src/sql/21_contract_action_tagging.sql").write_text(DDL_TAG, encoding="utf-8")
    (root / "resources/orders.yml").write_text(
        resources_yml(o.get("jobs", "edge")), encoding="utf-8")

    # the job registration case. "registered" is the correct form. "second_job_hidden" adds a
    # second job to the SAME resource file, which is the exact shape the platform loop stops
    # before reading. "no_owner" holds the job in tags.yml with no JobOwner.
    reg = o.get("job_registration")
    if reg:
        extra = ("    job_selftest_orders_export:\n"
                 "      name: job_selftest_orders_export\n" + SCHEDULE +
                 "      tasks:\n" + CREATE_TASK)
        if reg == "second_job_hidden":
            with (root / "resources/orders.yml").open("a", encoding="utf-8") as fh:
                fh.write(extra)
        owner = ("            JobOwner: selftest.owner@example.invalid\n"
                 if reg != "no_owner" else "")
        (root / "resources/tags.yml").write_text(
            "targets:\n  dev:\n    resources:\n      jobs:\n"
            "        job_selftest_orders_silver:\n"
            "          tags:\n"
            f"{owner}"
            "            CriticalStatus: Low\n", encoding="utf-8")
        (root / "resources/notification.yml").write_text(
            "targets:\n  prd:\n    resources:\n      jobs:\n"
            "        job_selftest_orders_silver:\n"
            "          webhook_notifications:\n"
            "            on_failure:\n"
            "              - id: 00000000-0000-0000-0000-000000000000\n", encoding="utf-8")

    target = o.get("target", "dev")
    prof = HERE / "profiles" / f"{name}.json"
    prof.parent.mkdir(parents=True, exist_ok=True)
    prof.write_text(json.dumps({"repo": name, "target": target}), encoding="utf-8")

    r = subprocess.run([PY, str(HERE / "acct_dab_inventory.py"), "--repo", name,
                        "--target", target], capture_output=True, text=True, cwd=str(HERE))
    if r.returncode != 0:
        raise SystemExit(f"the fixture {name} could not build a bundle inventory - "
                         f"{r.stderr.strip()[:400]}")
    p = Profile.load(name)
    inv = json.loads(p.out("dab_inventory.json").read_text(encoding="utf-8"))
    if not (inv.get("jobs") or {}):
        raise SystemExit(f"the fixture {name} produced a bundle inventory with 0 jobs")
    return p


# ------------------------------------------------------------------ the cases
# each case names the rule under test, the fixture option that changes 1 thing, and the
# status that rule must report. the config row is the one that carries a config_file.
CASES = [
    # rule 1 - a key is declared
    ("c2_r1_key_declared", "clean", {}, "PASS"),
    ("c2_r1_key_declared", "no key on a merge", {"primary_key": []}, "FAIL"),
    ("c2_r1_key_declared", "a declared immutable append",
     {"primary_key": [], "merge_strategy": "append", "is_immutable_event_stream": True},
     "SKIP"),
    # rule 2 - append with a key
    ("c2_r2_append_with_key", "clean", {}, "PASS"),
    ("c2_r2_append_with_key", "append and a key together",
     {"merge_strategy": "append"}, "FAIL"),
    # rule 3 - overwrite on an identity column
    ("c2_r3_overwrite_identity_key", "no identity column", {}, "SKIP"),
    ("c2_r3_overwrite_identity_key", "overwrite on an identity column and no business key",
     {"merge_strategy": "overwrite", "identity_key_column": "orders_sk",
      "primary_key": []}, "FAIL"),
    ("c2_r3_overwrite_identity_key", "overwrite on an identity column with a business key",
     {"merge_strategy": "overwrite", "identity_key_column": "orders_sk"}, "PASS"),
    # rule 4 - the config columns against the target ddl
    ("c2_r4_config_columns_in_ddl", "clean", {}, "PASS"),
    ("c2_r4_config_columns_in_ddl", "a column the ddl does not hold",
     {"column_not_in_ddl": "not_in_the_ddl"}, "FAIL"),
    ("c2_r4_config_columns_in_ddl", "no ddl in the repository", {"drop_ddl": True}, "FAIL"),
    # rule 5 - the producer contract
    ("c2_r5_producer_contract", "clean", {}, "PASS"),
    ("c2_r5_producer_contract", "a column the producing view does not output",
     {"ghost_source_column": True}, "FAIL"),
    # rule 6 - a framework view that is not safe to rebuild
    ("c2_r6_framework_view_reentrant", "clean", {}, "PASS"),
    ("c2_r6_framework_view_reentrant", "a window function in the framework view",
     {"window_view": True}, "FAIL"),
    # rule 7 - a Pacific instant stored as UTC
    ("c2_r7_utc_read_uses_pacific", "a schema the register does not list", {}, "SKIP"),
    ("c2_r7_utc_read_uses_pacific", "a bare date compare on a registered column",
     {"source_schema": "bronze_oaqct", "tz": "bare"}, "FAIL"),
    ("c2_r7_utc_read_uses_pacific", "the same compare through the wrapper",
     {"source_schema": "bronze_oaqct", "tz": "wrapped"}, "PASS"),
    # rule 8 - the framework appends the environment to a config declared catalog, so the
    # config must not carry one. the 3 shapes below are the 3 branches of that rule.
    ("c2_r8_config_catalog_env_free", "an environment free catalog", {}, "PASS"),
    ("c2_r8_config_catalog_env_free", "a catalog that already ends in the environment",
     {"catalog": "enterprise_dev"}, "FAIL"),
    ("c2_r8_config_catalog_env_free", "a catalog written as a template",
     {"catalog": "enterprise_{env}"}, "FAIL"),
    # rule 9 - the data quality failure strategy the framework accepts. an absent key is not
    # blocked, because a config that runs no policy never reads it.
    ("c2_r9_failure_strategy_known", "no strategy declared", {}, "PASS"),
    ("c2_r9_failure_strategy_known", "an accepted strategy",
     {"failure_strategy": "FAIL_ON_ERROR"}, "PASS"),
    ("c2_r9_failure_strategy_known", "a strategy the framework does not hold",
     {"failure_strategy": "FAIL"}, "FAIL"),
    # the deploy order graph
    ("c3_ddl_create_before_touch", "no numbered ddl pair", {}, "PASS"),
    ("c3_ddl_create_before_touch", "the create runs before the tag",
     {"ddl_order": "early"}, "PASS"),
    ("c3_ddl_create_before_touch", "the tag runs before the create",
     {"ddl_order": "late"}, "FAIL"),
    # the job registration rules. the middle case is the platform blind spot - a second job in
    # the SAME resource file, which the build loop never reads because it stops at the first.
    ("c3_job_registered_in_tags", "no tags.yml, so the contract is not adopted", {}, "SKIP"),
    ("c3_job_registered_in_tags", "the job is tagged with an owner",
     {"job_registration": "registered"}, "PASS"),
    ("c3_job_registered_in_tags", "a second job in the same file is untagged",
     {"job_registration": "second_job_hidden"}, "FAIL"),
    ("c3_job_registered_in_tags", "the job is in tags.yml with no JobOwner",
     {"job_registration": "no_owner"}, "FAIL"),
    ("c3_job_registered_in_notify", "no tags.yml, so the contract is not adopted", {}, "SKIP"),
    ("c3_job_registered_in_notify", "the job holds a webhook",
     {"job_registration": "registered"}, "PASS"),
    ("c3_job_registered_in_notify", "a second job in the same file has no alert",
     {"job_registration": "second_job_hidden"}, "FAIL"),
    ("c3_source_has_producer", "clean", {}, "PASS"),
    ("c3_source_has_producer", "the task names a config file that is absent",
     {"jobs": "missing_config"}, "FAIL"),
    ("c3_producer_edge_declared", "clean", {}, "PASS"),
    ("c3_producer_edge_declared", "no dependency on the creating task",
     {"jobs": "no_edge"}, "FAIL"),
    ("c3_scheduled_load_reads_manual", "clean", {}, "SKIP"),
    ("c3_scheduled_load_reads_manual", "a scheduled load reads a manual producer",
     {"jobs": "manual_producer"}, "FAIL"),
]

C3_RULES = ("c3_source_has_producer", "c3_producer_edge_declared",
            "c3_scheduled_load_reads_manual", "c3_ddl_create_before_touch",
            "c3_job_registered_in_tags", "c3_job_registered_in_notify")


def status_of(rows: list[dict], rule: str) -> str:
    """the status the rule reported on the config row, or a word that says why there is none.

    a rule may write several rows for 1 config, 1 per object it reads. FAIL wins, because a
    rule that fails on any object of a config must fail the build for that config.
    """
    got = [r["status"] for r in rows if r["test_name"] == rule and r.get("config_file")]
    if not got:
        return "NO ROW"
    if "FAIL" in got:
        return "FAIL"
    if "PASS" in got:
        return "PASS"
    return "SKIP"


def register_cases() -> list[tuple[str, str, bool]]:
    """rule 7's register check, proved both ways by pointing the rule at 2 register files."""
    good = ROOT / "register_owned.json"
    good.write_text(json.dumps({
        "owner": "a named platform lead", "wrapper": "from_utc_timestamp",
        "zone": "America/Los_Angeles",
        "columns": {"bronze_oaqct": ["last_update_date"]}}, indent=1), encoding="utf-8")
    return [("the shipped seed register, owner unassigned", str(qa_c2.TZ_REGISTER), False),
            ("a register a person owns", str(good), True)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true",
                    help="leave the built repositories on disk for inspection")
    a = ap.parse_args()

    print(f"the fixture root is {ROOT}")
    failures: list[str] = []
    n = 0

    # the register check first. it needs no fixture repository.
    for label, path, want_pass in register_cases():
        n += 1
        real = qa_c2.TZ_REGISTER
        qa_c2.TZ_REGISTER = Path(path)
        try:
            _reg, gap = qa_c2.tz_register()
        finally:
            qa_c2.TZ_REGISTER = real
        got = "PASS" if not gap else "FAIL"
        want = "PASS" if want_pass else "FAIL"
        ok = got == want
        print(f"  {'ok  ' if ok else 'BAD '} c2_r7_tz_register_resolves - {label} "
              f"- want {want}, got {got}")
        if not ok:
            failures.append(f"c2_r7_tz_register_resolves - {label} - want {want}, got {got}")

    for i, (rule, label, opts, want) in enumerate(CASES):
        n += 1
        name = f"zz_selftest_{i:02d}_{rule}"
        p = build(name, opts)
        if rule in C3_RULES:
            rows = qa_c3.audit(p, preflight=False)
        else:
            rows = qa_c2.audit(p)
        got = status_of(rows, rule)
        ok = got == want
        print(f"  {'ok  ' if ok else 'BAD '} {rule} - {label} - want {want}, got {got}")
        if not ok:
            msg = next((r["message"] for r in rows
                        if r["test_name"] == rule and r["message"]), "")
            failures.append(f"{rule} - {label} - want {want}, got {got}. {msg[:200]}")

    # ---------------------------------------------------------- target invariance
    # C2 and C3 read the working copy only, so the verdict of every rule must be the same on
    # every deploy target. it was not. the sql text writes the catalog as enterprise_{env}
    # and the harness substituted the target NAME, while the bundle inventory substituted
    # var.env. on sbx the 2 names never joined, so every C3 graph rule reported not
    # applicable and the gate exited 0 on a repository it had not checked. this case is the
    # negative control for that defect. it fails on the code that carried it.
    base_rules = ["c2_r1_key_declared", "c2_r4_config_columns_in_ddl",
                  "c3_source_has_producer", "c3_producer_edge_declared",
                  "c3_scheduled_load_reads_manual"]
    want_map = None
    for target in ("dev", "tst", "sbx"):
        n += 1
        p = build(f"zz_selftest_tgt_{target}", {"jobs": "manual_producer", "target": target})
        rows = qa_c3.audit(p, preflight=False) + qa_c2.audit(p)
        got = {r: status_of(rows, r) for r in base_rules}
        if want_map is None:
            want_map = got
            print(f"  ok   target invariance - {target} is the reference - {got}")
            continue
        ok = got == want_map
        print(f"  {'ok  ' if ok else 'BAD '} target invariance - {target} must match dev "
              f"- want {want_map}, got {got}")
        if not ok:
            failures.append(f"target invariance - {target} - want {want_map}, got {got}")

    # the invariance cases above give each target its own repository name, so each one gets a
    # fresh profile. that hid a second defect. a profile written by an earlier run kept the
    # target it was first written with, while the bundle inventory resolved the DECLARED
    # target. the layers then named enterprise_dev and the inventory named enterprise_prd, the
    # 2 never joined, and a prd run on edh-enterprise-accounting-deng reported 146 failures
    # that do not exist. measured 2026-08-07, see 49_accounting_adopt/ADOPTION.md.
    #
    # this case asserts the binding, not the counters. the fixture repository is too small to
    # show the count move - i ran it on the code that carried the defect and the counts did not
    # change - so a count comparison here would be a control that can never fail. the invariant
    # that does fail on the old code is the profile itself. the declaration is committed to the
    # repository under test and the profile is local scratch, so after any run the profile must
    # carry the declared target.
    stale_repo = "zz_selftest_stale_target"
    stale_prof = HERE / "profiles" / f"{stale_repo}.json"
    for target in ("dev", "tst"):
        n += 1
        p = build(stale_repo, {"jobs": "manual_producer", "target": "dev"})
        (p.path / "tests" / "qa").mkdir(parents=True, exist_ok=True)
        (p.path / "tests" / "qa" / "qa_gate.yml").write_text(
            f"gate:\n  repo: {stale_repo}\n  target: {target}\n  enforcement: block\n",
            encoding="utf-8")
        subprocess.run([sys.executable, str(HERE / "qa_config_gate.py"),
                        "--input-dir", str(p.path), "--strict"],
                       capture_output=True, text=True)
        bound = str(json.loads(stale_prof.read_text(encoding="utf-8")).get("target"))
        ok = bound == target
        print(f"  {'ok  ' if ok else 'BAD '} stale target - the declaration says {target}, the "
              f"bound profile says {bound}")
        if not ok:
            failures.append(f"stale target - declared {target}, the profile bound {bound}")
    stale_prof.unlink(missing_ok=True)

    # the gate must never report a verdict about a tree the caller did not name. an earlier
    # version printed the difference and carried on, so --input-dir was silently overridden by
    # whatever an earlier run had bound. these 2 cases hold the driver to the caller's word.
    bind_repo = "zz_selftest_bind"
    bind_prof = HERE / "profiles" / f"{bind_repo}.json"
    tree_a, tree_b = ROOT / "bind_a", ROOT / "bind_b"
    for t in (tree_a, tree_b):
        (t / "tests" / "qa").mkdir(parents=True, exist_ok=True)
        (t / "tests" / "qa" / "qa_gate.yml").write_text(
            f"gate:\n  repo: {bind_repo}\n  target: dev\n  enforcement: block\n", encoding="utf-8")
    bind_prof.parent.mkdir(parents=True, exist_ok=True)
    bind_prof.write_text(json.dumps({"repo": bind_repo, "target": "dev",
                                     "local_path": str(tree_a).replace("\\", "/")}, indent=1),
                         encoding="utf-8")

    gate = [sys.executable, str(HERE / "qa_config_gate.py"), "--input-dir", str(tree_b)]
    for label, argv, want in (("a bound profile that names another tree stops the run", gate, 2),
                              ("--rebind moves the profile to the named tree", gate + ["--rebind"],
                               None)):
        n += 1
        r = subprocess.run(argv, capture_output=True, text=True)
        if want is None:
            ok = "the gate cannot run - profile" not in r.stdout
        else:
            ok = r.returncode == want and "the gate cannot run - profile" in r.stdout
        print(f"  {'ok  ' if ok else 'BAD '} input directory - {label} - exit {r.returncode}")
        if not ok:
            failures.append(f"input directory - {label} - exit {r.returncode}")
    bind_prof.unlink(missing_ok=True)

    for f in HERE.glob("profiles/zz_selftest_*.json"):
        f.unlink(missing_ok=True)

    print()
    if failures:
        print(f"the self test FAILED. {len(failures)} of {n} cases did not hold.")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"the self test passed. {n} cases, every rule proved to fail and to pass.")
    if not a.keep:
        shutil.rmtree(ROOT, ignore_errors=True)
    else:
        print(f"the fixtures are kept at {ROOT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
