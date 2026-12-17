"""prove every layer c4 check fails as well as passes.

the estate's dominant defect is a control that runs, prints a pass, and cannot fail. 10 proven
instances are on the register. so a c4 check does not count as present until this file has made
it fail on a real tree and then made it pass again.

each case copies the bound working copy, mutates 1 thing, runs the layer, and asserts the count
of 1 named check moved in the expected direction.

    python qa_c4_selftest.py --repo edh-enterprise-accounting-deng

owner - harsh kumar. 2026-08-09.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from qa_repo import Profile  # noqa: E402

PY = sys.executable


def counts(repo: str, tree: Path) -> dict[str, dict]:
    """bind a scratch profile at `tree`, run the inventory and layer c4, return by_check."""
    prof = HERE / "profiles" / f"{repo}.json"
    saved = prof.read_text(encoding="utf-8")
    d = json.loads(saved)
    d["local_path"] = str(tree).replace("\\", "/")
    prof.write_text(json.dumps(d, indent=1), encoding="utf-8")
    try:
        # pin the encoding. python subprocess defaults to cp1252 on windows, and 1 non ascii
        # byte in a sql comment then raises and hides the real result of the case.
        subprocess.run([PY, str(HERE / "acct_dab_inventory.py"), "--repo", repo,
                        "--target", d.get("target", "dev")],
                       cwd=HERE, capture_output=True, text=True, check=False,
                       encoding="utf-8", errors="replace")
        subprocess.run([PY, str(HERE / "qa_c4.py"), "run", "--repo", repo],
                       cwd=HERE, capture_output=True, text=True, check=False,
                       encoding="utf-8", errors="replace")
        out = Profile.load(repo).out("layerc4.json")
        return json.loads(out.read_text(encoding="utf-8"))
    finally:
        prof.write_text(saved, encoding="utf-8")


def fails(rep: dict, check: str) -> int:
    return int((rep.get("by_check") or {}).get(check, {}).get("FAIL", 0))


def mutate_add_rawsql_task(tree: Path) -> str:
    """add 1 raw sql task to an existing job. the counting check must rise by 1."""
    import yaml
    f = sorted((tree / "resources").rglob("*.yml"))
    target = None
    for p in f:
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        jobs = (((d.get("resources") or {}).get("jobs")) or {})
        for jk, job in jobs.items():
            if job.get("tasks"):
                target = (p, d, jk)
                break
        if target:
            break
    assert target, "no resource file with a job was found"
    p, d, jk = target
    job = d["resources"]["jobs"][jk]
    job["tasks"].append({
        "task_key": "zz_selftest_rawsql_task",
        "notebook_task": {
            "notebook_path": "../../src/notebooks/generic_sql_runner.ipynb",
            "base_parameters": {
                "sql_script_path": "${workspace.root_path}/files/src/sql/silver/ddl/employee/"},
        },
    })
    p.write_text(yaml.safe_dump(d, sort_keys=False), encoding="utf-8")
    return f"added a raw sql task to {jk} in {p.name}"


def mutate_break_a_path(tree: Path) -> str:
    """rename a real sql folder away. the path check must rise by 1."""
    folder = tree / "src" / "sql" / "silver" / "ddl" / "employee"
    assert folder.is_dir(), folder
    folder.rename(folder.parent / "employee_zz_selftest_moved")
    return "renamed src/sql/silver/ddl/employee away"


def mutate_blank_a_file(tree: Path) -> str:
    """comment every line of a sql file. the write target check must rise."""
    f = next((tree / "src" / "sql").rglob("*.sql"))
    text = f.read_text(encoding="utf-8", errors="replace")
    f.write_text("\n".join("-- " + ln for ln in text.splitlines()), encoding="utf-8")
    return f"commented out every line of {f.name}"


# ---------------------------------------------------------------------------------------
# the producer edge cases. they all plant the SAME job, and each one changes 1 thing.
#
# why a planted job and not the estate. the earlier case declared depends_on on the tasks the
# control run reported, and asserted the count fell. every row the control reported was later
# proved a false positive, so after the repair the control reports 0 and a fall from 0 is not
# possible. a case that can only ever pass is the exact defect this file exists to catch.
#
# the plant gives the check a producer edge it must report. case R1 proves the check still goes
# red. cases R2, R3 and R4 change 1 thing each and the count must NOT move, which is what proves
# each part of the repair does not over report. R1 and R2 differ by 1 depends_on line only.
_PLANT_SQL = "src/sql/zz_selftest_khar"
_PLANT_YML = "resources/zz_selftest_planted.yml"
_PLANT_JOB = "zz_selftest_planted_job"
_MAKE = "CREATE TABLE enterprise_dev.zz_selftest_khar.planted_table AS SELECT 1 AS c;\n"
_ALTER = "ALTER TABLE enterprise_dev.zz_selftest_khar.planted_table ADD COLUMNS (d INT);\n"
_UPDATE = "UPDATE enterprise_dev.zz_selftest_khar.planted_table SET c = 2;\n"
_MID = "CREATE TABLE enterprise_dev.zz_selftest_khar.mid_table AS SELECT 1 AS c;\n"
_READ = ("INSERT INTO enterprise_dev.zz_selftest_khar.planted_sink\n"
         "SELECT c FROM enterprise_dev.zz_selftest_khar.planted_table;\n")


def _plant(tree: Path, deps: dict[str, list[str]], producer_sql: str = _MAKE,
           with_mid: bool = False) -> str:
    """write 1 new job whose reader reads a table another task in the same job creates.

    deps maps a planted task key to the task keys it waits for. producer_sql is the body of the
    producer task, so a case can swap a create for an alter. with_mid adds a middle task, which
    is how a transitive wait is planted.
    """
    import yaml
    bodies = {"producer": producer_sql, "reader": _READ}
    if with_mid:
        bodies["mid"] = _MID
    for name, body in bodies.items():
        d = tree / _PLANT_SQL.replace("/", "\\") / name
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.sql").write_text(body, encoding="utf-8")

    def task(name: str) -> dict:
        key = f"zz_plant_{name}"
        t = {
            "task_key": key,
            "notebook_task": {
                "notebook_path": "../../src/notebooks/generic_sql_runner.ipynb",
                "base_parameters": {
                    "sql_script_path":
                        "${workspace.root_path}/files/" + f"{_PLANT_SQL}/{name}/"},
            },
        }
        if deps.get(key):
            t["depends_on"] = [{"task_key": k} for k in deps[key]]
        return t

    doc = {"resources": {"jobs": {_PLANT_JOB: {
        "name": _PLANT_JOB,
        "tasks": [task(n) for n in bodies],
    }}}}
    f = tree / _PLANT_YML.replace("/", "\\")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return f"planted {_PLANT_JOB} with {len(bodies)} raw sql task(s), depends_on {deps or '{}'}"


def mutate_plant_producer_edge(tree: Path) -> str:
    """the reader declares nothing. the check MUST report the edge."""
    return _plant(tree, {})


def mutate_plant_edge_declared(tree: Path) -> str:
    """the reader waits for the producer directly. the check must stay quiet."""
    return _plant(tree, {"zz_plant_reader": ["zz_plant_producer"]})


def mutate_plant_edge_transitive(tree: Path) -> str:
    """the reader waits for a middle task which waits for the producer. still quiet."""
    return _plant(tree, {"zz_plant_reader": ["zz_plant_mid"],
                         "zz_plant_mid": ["zz_plant_producer"]}, with_mid=True)


def mutate_plant_edge_cycle(tree: Path) -> str:
    """the producer already waits for the reader. asking for the edge would make a cycle."""
    return _plant(tree, {"zz_plant_producer": ["zz_plant_reader"]})


def mutate_plant_edge_alter_only(tree: Path) -> str:
    """the producer only alters the table. an alter needs it to exist, so the check is quiet."""
    return _plant(tree, {}, producer_sql=_ALTER)


def mutate_plant_edge_update_only(tree: Path) -> str:
    """the producer only updates the table. an update fills it, so the check MUST report it.

    this case is the pair of the alter case. the 2 plants differ by the sql verb and by nothing
    else. without it, the alter case would also pass when the object name never resolved, and it
    would prove nothing.
    """
    return _plant(tree, {}, producer_sql=_UPDATE)


# ---------------------------------------------------------------------------------------
# the content cases. each one plants 1 raw sql task with a body written for the case, so the
# case controls every word the check reads.
#
# every check gets a red case and at least 1 green case. a green case is not decoration. 3 of
# them carry a false positive that a first draft of the rule actually produced on the bound
# tree, so the green case is the proof that the repair holds -
#   the string case      - a literal catalog inside a COMMENT text
#   the alias case       - a table alias whose name ends in _prod
#   the where case       - a DELETE FROM that carries a WHERE
_C_SQL = "src/sql/zz_selftest_content_khar"
_C_YML = "resources/zz_selftest_content.yml"
_C_JOB = "zz_selftest_content_job"


def _plant_content(tree: Path, folder: str, body: str) -> str:
    """write 1 raw sql task whose single file holds `body`, under `folder`."""
    import yaml
    d = tree / _C_SQL.replace("/", "\\") / folder
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{folder}.sql").write_text(body, encoding="utf-8")
    doc = {"resources": {"jobs": {_C_JOB: {"name": _C_JOB, "tasks": [{
        "task_key": f"zz_content_{folder}",
        "notebook_task": {
            "notebook_path": "../../src/notebooks/generic_sql_runner.ipynb",
            "base_parameters": {
                "sql_script_path":
                    "${workspace.root_path}/files/" + f"{_C_SQL}/{folder}/"},
        },
    }]}}}}
    f = tree / _C_YML.replace("/", "\\")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return f"planted {folder} - {' '.join(body.split())[:70]}"


# ---- c4_rawsql_catalog_env_free
def mut_env_literal(tree: Path) -> str:
    return _plant_content(tree, "envlit",
                          "CREATE TABLE enterprise_prd.silver_zz.t AS SELECT 1 AS c;\n")


def mut_env_template(tree: Path) -> str:
    return _plant_content(tree, "envtmpl",
                          "CREATE TABLE enterprise_{env}.silver_zz.t AS SELECT 1 AS c;\n")


def mut_env_in_string(tree: Path) -> str:
    """the literal sits inside a COMMENT text only. no object is named, so no row."""
    return _plant_content(tree, "envstr",
                          "CREATE TABLE enterprise_{env}.silver_zz.t\n"
                          "COMMENT 'a copy of enterprise_ingest_stg.bronze_oaqct.gl_ledgers'\n"
                          "AS SELECT 1 AS c;\n")


def mut_env_alias(tree: Path) -> str:
    """gold_prod is a table alias, not a catalog. a 2 part name must never be read as one."""
    return _plant_content(tree, "envalias",
                          "CREATE TABLE enterprise_{env}.silver_zz.t AS\n"
                          "SELECT gold_prod.c FROM enterprise_{env}.gold_zz.p gold_prod;\n")


# ---- c4_rawsql_write_qualified
def mut_write_2part(tree: Path) -> str:
    return _plant_content(tree, "w2part",
                          "INSERT INTO silver_zz.t SELECT 1 AS c;\n")


def mut_write_3part(tree: Path) -> str:
    return _plant_content(tree, "w3part",
                          "INSERT INTO enterprise_{env}.silver_zz.t SELECT 1 AS c;\n")


# ---- c4_rawsql_destructive_declared
def mut_destructive_plain(tree: Path) -> str:
    return _plant_content(tree, "plainbody",
                          "TRUNCATE TABLE enterprise_{env}.silver_zz.t;\n")


def mut_destructive_declared(tree: Path) -> str:
    """the same statement in a folder whose name declares it. the check must stay quiet."""
    return _plant_content(tree, "truncate_commands",
                          "TRUNCATE TABLE enterprise_{env}.silver_zz.t;\n")


def mut_destructive_delete_where(tree: Path) -> str:
    """a DELETE FROM with a WHERE removes named rows, so it is not the losing shape."""
    return _plant_content(tree, "delwhere",
                          "DELETE FROM enterprise_{env}.silver_zz.t WHERE c = 1;\n")


# ---- c4_rawsql_select_star_persist
def mut_star_persist(tree: Path) -> str:
    return _plant_content(tree, "starpersist",
                          "INSERT INTO enterprise_{env}.silver_zz.t\n"
                          "SELECT * FROM enterprise_{env}.silver_zz.s;\n")


def mut_star_named(tree: Path) -> str:
    return _plant_content(tree, "starnamed",
                          "INSERT INTO enterprise_{env}.silver_zz.t\n"
                          "SELECT c, d FROM enterprise_{env}.silver_zz.s;\n")


def mut_star_exists(tree: Path) -> str:
    """EXISTS (SELECT *) reads no column, so it carries no column order risk."""
    return _plant_content(tree, "starexists",
                          "INSERT INTO enterprise_{env}.silver_zz.t\n"
                          "SELECT c FROM enterprise_{env}.silver_zz.s WHERE EXISTS\n"
                          "(SELECT * FROM enterprise_{env}.silver_zz.u);\n")


# check, mutate, direction, why, plant. plant marks a case that adds tasks, and the runner
# then proves the plant actually reached the inventory. without that proof a "same" case would
# also pass when the plant silently failed to parse.
CASES = [
    ("c4_rawsql_task_counted", mutate_add_rawsql_task, "up", False,
     "a new raw sql task must raise the count the baseline froze"),
    ("c4_rawsql_path_resolves", mutate_break_a_path, "up", False,
     "a task pointing at a folder that is gone must fail"),
    ("c4_rawsql_write_target", mutate_blank_a_file, "up", False,
     "a file with no executable statement must fail"),
    ("c4_rawsql_producer_edge", mutate_plant_producer_edge, "up", True,
     "a real producer edge with no depends_on must fail. this is the red proof"),
    ("c4_rawsql_producer_edge", mutate_plant_edge_declared, "same", True,
     "the same plant with the depends_on declared must not fail"),
    ("c4_rawsql_producer_edge", mutate_plant_edge_transitive, "same", True,
     "a wait through a middle task still runs the read after the write"),
    ("c4_rawsql_producer_edge", mutate_plant_edge_cycle, "same", True,
     "the producer already waits for the reader, so the ask would make a cycle"),
    ("c4_rawsql_producer_edge", mutate_plant_edge_alter_only, "same", True,
     "an alter needs the object to exist, so it never makes a task the producer"),
    ("c4_rawsql_producer_edge", mutate_plant_edge_update_only, "up", True,
     "an update fills the object, so it is a producer and the edge must still fail"),

    ("c4_rawsql_catalog_env_free", mut_env_literal, "up", True,
     "a literal enterprise_prd in a file the bundle deploys everywhere must fail"),
    ("c4_rawsql_catalog_env_free", mut_env_template, "same", True,
     "enterprise_{env} is the estate form and it must never fail"),
    ("c4_rawsql_catalog_env_free", mut_env_in_string, "same", True,
     "a catalog named inside a COMMENT text names no object, so it must not fail"),
    ("c4_rawsql_catalog_env_free", mut_env_alias, "same", True,
     "gold_prod is a table alias. only the first part of a 3 part name is a catalog"),

    ("c4_rawsql_write_qualified", mut_write_2part, "up", True,
     "a 2 part write target resolves against the session catalog and must fail"),
    ("c4_rawsql_write_qualified", mut_write_3part, "same", True,
     "a 3 part write target names its catalog and must not fail"),

    ("c4_rawsql_destructive_declared", mut_destructive_plain, "up", True,
     "a truncate in a folder that declares nothing must fail"),
    ("c4_rawsql_destructive_declared", mut_destructive_declared, "same", True,
     "the same truncate in a folder named truncate_commands must not fail"),
    ("c4_rawsql_destructive_declared", mut_destructive_delete_where, "same", True,
     "a delete with a where removes named rows, so it must not fail"),

    ("c4_rawsql_select_star_persist", mut_star_persist, "up", True,
     "SELECT * into a table that survives the run must fail"),
    ("c4_rawsql_select_star_persist", mut_star_named, "same", True,
     "a named column list must not fail"),
    ("c4_rawsql_select_star_persist", mut_star_exists, "same", True,
     "EXISTS (SELECT *) reads no column, so it must not fail"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    a = ap.parse_args()

    base_tree = Path(json.loads((HERE / "profiles" / f"{a.repo}.json")
                                .read_text(encoding="utf-8"))["local_path"])
    print(f"control tree {base_tree}")
    control = counts(a.repo, base_tree)
    print(f"control - {control['n_fail']} failing rows, "
          f"{control.get('n_rawsql_tasks')} raw sql task(s)")
    for k in sorted(control["by_check"]):
        print(f"  {fails(control, k):5d} fail   {k}")

    bad = 0
    for check, mutate, direction, plant, why in CASES:
        with tempfile.TemporaryDirectory(prefix="zz_c4_") as td:
            tree = Path(td) / "t"
            shutil.copytree(base_tree, tree)
            what = mutate(tree)
            rep = counts(a.repo, tree)
            before, after = fails(control, check), fails(rep, check)
            if direction == "up":
                moved = after > before
            elif direction == "down":
                moved = after < before
            else:
                moved = after == before
            # a "same" case reads as a pass when the plant never reached the inventory. so
            # prove the plant landed, by the raw sql task count the layer itself reports.
            landed = True
            if plant:
                landed = (rep.get("n_rawsql_tasks") or 0) > (control.get("n_rawsql_tasks") or 0)
            ok = moved and landed
            print(f"{'PASS' if ok else 'FAIL'}  {check}  {before} -> {after}  ({direction})"
                  f"  tasks {control.get('n_rawsql_tasks')} -> {rep.get('n_rawsql_tasks')}"
                  f"  {what}")
            if not landed:
                bad += 1
                print("      the plant did not reach the inventory, so this case proves nothing")
            elif not moved:
                bad += 1
                print(f"      this check did not move as required. {why}")

    # rebuild the control artifact, so the folder is not left holding a mutated run
    counts(a.repo, base_tree)
    print(f"---- cases={len(CASES)} failed={bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
