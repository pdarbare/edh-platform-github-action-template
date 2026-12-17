"""C3 - the producer and consumer graph, and the deploy order check. pre-merge, no workspace.

verdict - this module builds 1 graph per bundle. a node is a task. an edge is a declared
dependency. it then asks 1 question of every object a load task reads - which task creates
this object, and does the load task wait for that task.

the incident this closes, measured, not asserted. the job
job_data_deng_revenue_die_cost_allocation_silver failed 4 times in a row, 2026-05-15 to
2026-05-18, with TABLE_OR_VIEW_NOT_FOUND on
enterprise_prd.silver_lookup.lookup_glob_d_item_qct. the view is created by a second job,
job_data_deng_revenue_die_cost_allocation_silver_ddl, which carries no schedule. the load
task declares depends_on []. the record counts 17 production incidents of this shape.

  c3_source_has_producer          pre-merge. a task in this bundle puts the object in place
  c3_producer_edge_declared       pre-merge. the load task waits for that task
  c3_scheduled_load_reads_manual  pre-merge. a scheduled load reads an object that only a
                                  manual job creates. this is the exact incident shape
  c3_ddl_create_before_touch      pre-merge. inside 1 sql folder, the file that creates an
                                  object runs before the file that alters it
  c3_job_registered_in_tags       pre-merge. every job a resource file declares is in
                                  tags.yml, with a JobOwner and a CriticalStatus
  c3_job_registered_in_notify     pre-merge. every job a resource file declares is in
                                  notification.yml, with webhook_notifications
  c3_source_exists                post deploy. information_schema holds the object

the binding rule - a check that cannot resolve its input FAILS. when the bundle inventory is
absent or holds no job, this module writes no result and exits 2, and qa_ci.py stops the
build. it never reports an empty pass.

    python qa_c3.py run --repo edh-enterprise-order-management-deng
    python qa_c3.py run --repo <repo> --preflight
"""
from __future__ import annotations

import argparse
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

from qa_c2 import (_norm_obj, _statements, lookup_namespace, norm_config_path,  # noqa: E402
                   source_reads)
from qa_layer0 import column_index, config_catalogs, entries, qualify  # noqa: E402
from qa_repo import Profile  # noqa: E402

_JOB_REF = re.compile(r"resources\.jobs\.([A-Za-z0-9_\-]+)")
_WRITE = re.compile(
    r"\b(create\s+(?:or\s+replace\s+)?(?:external\s+|streaming\s+)?table(?:\s+if\s+not\s+exists)?"
    r"|create\s+(?:or\s+replace\s+)?(?:temporary\s+|temp\s+|materialized\s+)?view"
    r"(?:\s+if\s+not\s+exists)?)\s+([A-Za-z0-9_.`${}\-]+)", re.I)


# the statement shapes that need the object to exist already. ALTER TABLE ... SET TAGS is the
# one that caused the incident, and INSERT and MERGE fail the same way for the same reason.
_TOUCH = re.compile(r"\b(?:alter\s+table|alter\s+view|insert\s+into|merge\s+into)\s+"
                    r"([A-Za-z0-9_.`${}\-]+)", re.I)


def runner_order(names: list[str]) -> list[str]:
    """the sql file names in the exact order the framework runner will execute them.

    COPIED from get_sorted_sql_files in src/notebooks/generic_sql_runner.ipynb of
    edh-enterprise-dbx-framework-deng, read 2026-08-08. the sort key is every digit in the file
    name concatenated and read as 1 integer, so 21_req_contract_action.sql sorts as 21 and a
    name with no digit sorts as 0.

    the runner holds a second ordering, get_ordered_sql_files, which parses the LEADING numeric
    prefix instead. it is used only when the ledger_enabled widget is true, and that widget
    defaults to false, so every job today runs the legacy order this function copies. a folder
    that is correct here and wrong under the ledger order is not blocked, because blocking a
    change the build accepts is how a gate gets switched off.
    """
    return sorted([n for n in names if n.endswith(".sql")],
                  key=lambda x: int("".join(filter(str.isdigit, x)) or 0))


def ddl_order_faults(p: Profile) -> list[tuple[str, str, str, str]]:
    """every place 1 sql folder alters an object that a LATER file in the same folder creates.

    the incident, measured. on 2026-08-07 a change added a table in 21_req_contract_action.sql
    and a tag statement for it in 20_corp_procurement_tables_tagging.sql. file 20 ran first,
    the table did not exist, and the runner calls raise on the first failed statement. the job
    stopped at file 20, file 21 never ran, the table could never be created, and the 17 other
    tables in file 20 stopped being tagged. the fault stayed latent for a month.

    the change passed the static gate, the job registration gate and databricks bundle validate
    on both targets. not one of them reads a ddl folder as an ordered whole.

    the rule is narrow on purpose. it blocks ONLY when the SAME folder creates the object in a
    LATER file. an object this folder never creates is owned elsewhere - the framework creates
    the checkpoint tables, for example - so the runner is right to touch it and a block there
    would fail a change the build accepts.

    returns (folder, touching file, object, creating file).
    """
    out: list[tuple[str, str, str, str]] = []
    root = p.path
    for folder in sorted({f.parent for f in root.glob("src/**/*.sql")}):
        rel_folder = os.path.relpath(folder, root).replace("\\", "/")
        order = runner_order([f.name for f in folder.iterdir() if f.is_file()])
        per_file: dict[str, list[str]] = {}
        for name in order:
            try:
                per_file[name] = _statements((folder / name).read_text(encoding="utf-8",
                                                                      errors="replace"))
            except OSError:
                per_file[name] = []

        creates_at: dict[str, int] = {}
        for pos, name in enumerate(order):
            for stmt in per_file[name]:
                m = _WRITE.search(stmt)
                if m:
                    creates_at.setdefault(m.group(2).replace("`", "").strip().lower(), pos)

        for pos, name in enumerate(order):
            for stmt in per_file[name]:
                m = _TOUCH.search(stmt)
                if not m:
                    continue
                obj = m.group(1).replace("`", "").strip()
                made_at = creates_at.get(obj.lower())
                if made_at is not None and made_at > pos:
                    out.append((rel_folder, name, obj, order[made_at]))
    return out


# the job names the platform gate does not check. COPIED from validateJobConfiguration in
# src/com/qualcomm/soait/jenkins/pipeline/DatabricksPipeline.groovy, where the same expression
# skips a job at both the tags check and the notification check. a one time or ddl job carries
# no schedule and no owner on purpose, so holding it to the same rule would fail a change the
# build accepts.
_JOB_EXEMPT = re.compile(r"[-_](?:ddl|dml|dql|dcl|history|onetime)[-_]?", re.I)
_YAML_KEY = re.compile(r"^([\w-]+)\s*:")


def declared_jobs(path: Path) -> list[str]:
    """every job name 1 resource file declares under resources.jobs, in file order.

    COPIED from the resource file loop of validateJobConfiguration in DatabricksPipeline.groovy,
    read 2026-08-08, with 2 deliberate differences. both are recorded because a copy that changes
    its source has to say so.

    1. the platform loop stops at the FIRST job key and reads no further, so a resource file that
       declares 2 jobs has 1 checked and the rest invisible. measured 2026-08-08 across the 4
       cloned github organisations - 44 resource files declare more than 1 job, and 177 jobs are
       never read. the plural wording of the platform error message, and its own tags.yml loop
       which reads every job, both show the intent is every job. the stop is a defect in the
       source, not the rule, so this copy does not carry it over.
    2. the platform matches any key at any depth, so a job key written with a space before the
       colon is missed and the first nested key is read as the job name instead. proven on
       resources/sfqct_scm/sales_cancel_pushout.yml of edh-enterprise-federated-deng, where the
       key "fed_scm_sales_cancel_pushout_ddl :" carries a trailing space and the platform reads
       the job name as "schedule". this copy pins the indent of the first job key and takes only
       the keys at that same indent, so a nested key is never read as a job.
    """
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return []
    in_resources = in_jobs = False
    indent: int | None = None
    out: list[str] = []
    for line in lines:
        t = line.strip()
        if not t or t.startswith("#"):
            continue
        col = line.index(t)
        if t == "resources:":
            in_resources = True
            continue
        if in_resources and t == "jobs:":
            in_jobs, indent = True, None
            continue
        if in_jobs:
            m = _YAML_KEY.match(t)
            if not m:
                continue
            if indent is None:
                indent = col
            if col == indent:
                out.append(m.group(1))
            elif col < indent:
                in_jobs = False
    return out


def tags_register(path: Path) -> dict[str, dict[str, bool]]:
    """every job tags.yml declares, and whether it carries a JobOwner and a CriticalStatus.

    COPIED from the tags.yml loop of validateJobConfiguration, including its fixed indents - a
    job name sits at 8 spaces and a tag at 12. the indents are the platform contract, so a file
    that indents differently fails there and must fail here for the same reason.
    """
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return {}
    start = -1
    for i, line in enumerate(lines):
        if line.strip() == "jobs:":
            start = i
            break
    if start < 0:
        return {}
    out: dict[str, dict[str, bool]] = {}
    cur: str | None = None
    for line in lines[start + 1:]:
        t = line.strip()
        if not t:
            continue
        col = line.index(t)
        if col == 8 and t.endswith(":"):
            cur = t[:-1]
            out[cur] = {"owner": False, "critical": False}
        elif cur and col == 12:
            if t.startswith("JobOwner:"):
                out[cur]["owner"] = True
            elif t.startswith("CriticalStatus:"):
                out[cur]["critical"] = True
        elif col < 8:
            break
    return out


def notification_register(path: Path) -> dict[str, bool]:
    """every job notification.yml declares for the prd target, and whether it holds a webhook.

    COPIED from the notification block of validateJobConfiguration, which reads
    targets.prd.resources.jobs and nothing else.
    """
    try:
        import yaml
        doc = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace")) or {}
    except (OSError, ImportError, Exception):  # noqa: B014
        return {}
    jobs = (((doc.get("targets") or {}).get("prd") or {})
            .get("resources") or {}).get("jobs") or {}
    return {k: isinstance(v, dict) and "webhook_notifications" in v for k, v in jobs.items()}


def creates_by_file(p: Profile) -> dict[str, set[str]]:
    """sql file path -> the objects that file creates, in the canonical 3 part form."""
    out: dict[str, set[str]] = {}
    root = p.path
    for f in root.glob("src/**/*.sql"):
        rel = os.path.relpath(f, root).replace("\\", "/")
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        made: set[str] = set()
        for st in _statements(text):
            for m in _WRITE.finditer(st):
                fq = _norm_obj(m.group(2), p)
                if fq.count(".") == 2:
                    made.add(fq)
        if made:
            out[rel] = made
    return out


def graph(p: Profile, inv: dict, cfg_targets: dict[str, list[str]]) -> dict:
    """the producer and consumer graph of 1 bundle.

    a producer is a task that puts an object in place. 2 kinds of task produce - a sql runner
    task that holds a CREATE statement, and a load task that writes its own config target. a
    silver load that feeds a gold load is the second kind, and it is the common case, so a
    graph built on the sql tasks alone would miss most of the real edges.
    """
    made = creates_by_file(p)
    tasks: dict[tuple[str, str], dict] = {}
    producers: dict[str, list[tuple[str, str]]] = defaultdict(list)
    deps: dict[tuple[str, str], set[str]] = {}
    runjob: dict[tuple[str, str], str] = {}
    for jk, j in (inv.get("jobs") or {}).items():
        for t in j.get("tasks") or []:
            tk = str(t.get("task_key") or "")
            node = (jk, tk)
            tasks[node] = {"job": jk, "task": tk, "yml": j.get("yml"),
                           "scheduled": bool(j.get("has_schedule")),
                           "config": t.get("config_path"), "kind": t.get("kind")}
            deps[node] = {str(x) for x in (t.get("depends_on") or [])}
            rj = t.get("run_job") or {}
            ref = _JOB_REF.search(json.dumps(rj)) if rj else None
            if ref:
                runjob[node] = ref.group(1)
            for sf in (t.get("sql_files") or []):
                for fq in made.get(str(sf).replace("\\", "/"), set()):
                    producers[fq].append(node)
                    tasks[node].setdefault("creates", set()).add(fq)
            for fq in cfg_targets.get(norm_config_path(t.get("config_path") or ""), []):
                producers[fq].append(node)
                tasks[node].setdefault("creates", set()).add(fq)
    return {"tasks": tasks, "producers": dict(producers), "deps": deps, "runjob": runjob}


def reachable(g: dict, node: tuple[str, str]) -> set[tuple[str, str]]:
    """every task the given task waits for, directly or through another task.

    2 kinds of edge are followed. depends_on inside 1 job, and a run_job task that starts a
    second job. a run_job edge reaches every task of the job it starts.
    """
    seen: set[tuple[str, str]] = set()
    stack = [node]
    jobs_done: set[str] = set()
    while stack:
        cur = stack.pop()
        jk, _tk = cur
        for up in g["deps"].get(cur, set()):
            nxt = (jk, up)
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
        tgt = g["runjob"].get(cur)
        if tgt and tgt not in jobs_done:
            jobs_done.add(tgt)
            for n in g["tasks"]:
                if n[0] == tgt and n not in seen:
                    seen.add(n)
                    stack.append(n)
    return seen


def live_objects(fqs: set[str]) -> tuple[set[str], dict[str, str]]:
    """the objects of the given set that exist in the environment, read once per catalog.

    the post deploy arm needs this. no artifact in the harness holds the whole catalogue -
    targets.json holds only the targets a repository declares - so the existence question is
    put to information_schema directly. read only, 1 query per catalog.

    returns the live set and a fault map, catalog -> the reason its read failed. the fault is
    per catalog on purpose. an earlier version returned 1 fault for the whole run, so 1
    unreadable catalog turned every row of the layer into a failure and hid which object was
    really missing. on 2026-08-07 that named 218 faults where 11 objects were at fault.
    """
    from _q import q
    by_cat: dict[str, set[str]] = defaultdict(set)
    for fq in fqs:
        if fq.count(".") == 2:
            by_cat[fq.split(".")[0]].add(fq.split(".")[1])
    live: set[str] = set()
    gaps: dict[str, str] = {}
    for cat, schemas in sorted(by_cat.items()):
        lst = ", ".join(f"'{s}'" for s in sorted(schemas))
        r = q(f"SELECT lower(table_schema), lower(table_name) FROM "
              f"{cat}.information_schema.tables WHERE lower(table_schema) IN ({lst})",
              timeout="50s", tries=1)
        if not r.get("ok"):
            gaps[cat] = str(r.get("error") or r.get("err") or "no reason was returned")[:300]
            continue
        for row in (r.get("rows") or []):
            live.add(f"{cat}.{row[0]}.{row[1]}")
    return live, gaps


def audit(p: Profile, preflight: bool = False) -> list[dict]:
    f = p.out("dab_inventory.json")
    if not f.exists():
        raise SystemExit(f"C3 cannot run - the bundle inventory is absent. build it first "
                         f"with acct_dab_inventory.py. expected {f}")
    inv = json.loads(f.read_text(encoding="utf-8"))
    if not (inv.get("jobs") or {}):
        raise SystemExit(f"C3 cannot run - {f} holds 0 jobs")

    idx, short = column_index(p)
    cats = {k.split(".")[0] for k in idx}
    by_config = config_catalogs(p)
    lns = lookup_namespace(p)
    ent_by_file: dict[str, list[dict]] = defaultdict(list)
    real_path: dict[str, str] = {}
    cfg_targets: dict[str, list[str]] = defaultdict(list)
    for rel, e in entries(p.path):
        if "_unparsable" in e:
            continue
        k = norm_config_path(rel)
        ent_by_file[k].append(e)
        real_path[k] = rel
        if e.get("target_table"):
            fq, _h = qualify(str(e.get("target_schema") or ""), str(e["target_table"]),
                             rel, short, by_config, p.catalog, cats)
            cfg_targets[k].append(fq)
    g = graph(p, inv, cfg_targets)

    # the post deploy arm reads the environment once, before the walk, so 1 query per catalog
    # answers every object instead of 1 query per object.
    live: set[str] = set()
    live_gap: dict[str, str] = {}
    if preflight:
        want: set[str] = set()
        for node, t in g["tasks"].items():
            k = norm_config_path(t.get("config") or "")
            for e in ent_by_file.get(k) or []:
                for fq, _c, _k in source_reads(e, p, lns.get(k, ("", ""))):
                    want.add(fq)
        live, live_gap = live_objects(want)

    rows: list[dict] = []

    def emit(name, dataset, ok, msg, cfg=None, sev="BLOCK", skip=False):
        rows.append({"test_name": name, "dataset": dataset,
                     "status": "SKIP" if skip else ("PASS" if ok else "FAIL"),
                     "severity": sev, "message": "" if ok and not skip else msg,
                     "config_file": cfg})

    # the ddl order rule is folder scoped, not task scoped, so it runs once before the walk.
    # a folder with no fault still emits, because a rule that emits nothing when it is clean
    # cannot be told apart from a rule that stopped running.
    faults = ddl_order_faults(p)
    by_folder = defaultdict(list)
    for folder, name, obj, made_in in faults:
        by_folder[folder].append((name, obj, made_in))
    for folder in sorted({os.path.relpath(f.parent, p.path).replace("\\", "/")
                          for f in p.path.glob("src/**/*.sql")}):
        bad = by_folder.get(folder) or []
        emit("c3_ddl_create_before_touch", folder, not bad,
             (f"{folder}/{bad[0][0]} alters {bad[0][1]}, and {bad[0][2]} in the same folder "
              f"creates it later in the run. the runner raises on the first failed statement, "
              f"so this file fails and every file after it is skipped. move the statement into "
              f"a file that sorts after {bad[0][2]}") if bad else "",
             folder)

    # the job registration rules are repository scoped, so they also run once before the walk.
    #
    # why the check is here and not left to the build. the platform runs the same check in
    # validateJobConfiguration, and 2 facts measured on 2026-08-08 make that too late. the
    # stage carries when { expression { !env.CHANGE_ID } }, so it never runs on a pull request
    # and only fires after the merge lands on develop. and 35 of the 78 repositories that hold
    # a resources folder never call it at all - 33 carry their own inline jenkinsfile and 2
    # carry none. only 43 use databricksBuildPipeline.
    # edh-enterprise-order-management-deng and edh-enterprise-federated-deng are both in that
    # shape and both hold a tags.yml nobody checks.
    #
    # the rule applies only when resources/tags.yml is present. a repository without that file
    # has not adopted the tag contract, the platform gate would fail on the missing file rather
    # than on a job, and failing it here would block a change the build accepts.
    tags_file = p.path / "resources" / "tags.yml"
    resource_files = sorted(f for f in p.path.glob("resources/**/*.yml")
                            if f.name not in ("tags.yml", "notification.yml"))
    if not tags_file.exists():
        emit("c3_job_registered_in_tags", p.repo, True,
             "resources/tags.yml is absent, so this repository has not adopted the job tag "
             "contract and the rule does not apply", "resources/tags.yml", skip=True)
        emit("c3_job_registered_in_notify", p.repo, True,
             "resources/tags.yml is absent, so this repository has not adopted the job tag "
             "contract and the rule does not apply", "resources/tags.yml", skip=True)
    else:
        tagged = tags_register(tags_file)
        notify_file = p.path / "resources" / "notification.yml"
        notified = notification_register(notify_file) if notify_file.exists() else {}
        seen_job = False
        for rf in resource_files:
            rel_rf = os.path.relpath(rf, p.path).replace("\\", "/")
            for job in declared_jobs(rf):
                if _JOB_EXEMPT.search(job):
                    continue
                seen_job = True
                info = tagged.get(job)
                if info is None:
                    why = (f"job {job} is declared in {rel_rf} and is absent from "
                           f"resources/tags.yml. the build fails this on develop, after the "
                           f"merge, so the pull request that added it reads green. add the job "
                           f"to tags.yml with a JobOwner and a CriticalStatus")
                elif not info["owner"] or not info["critical"]:
                    miss = ", ".join([n for n, ok in (("JobOwner", info["owner"]),
                                                      ("CriticalStatus", info["critical"]))
                                      if not ok])
                    why = (f"job {job} is in resources/tags.yml and carries no {miss}. an "
                           f"untagged job has no named owner when it fails at 03:00")
                else:
                    why = ""
                emit("c3_job_registered_in_tags", job, not why, why, rel_rf)

                if not notify_file.exists():
                    continue
                has_webhook = notified.get(job)
                if has_webhook is None:
                    nwhy = (f"job {job} is declared in {rel_rf} and is absent from the prd "
                            f"target of resources/notification.yml, so a production failure "
                            f"sends no alert")
                elif not has_webhook:
                    nwhy = (f"job {job} is in resources/notification.yml and declares no "
                            f"webhook_notifications, so the alert has nowhere to go")
                else:
                    nwhy = ""
                emit("c3_job_registered_in_notify", job, not nwhy, nwhy, rel_rf)
        if not seen_job:
            # a rule that emits nothing when it is clean cannot be told apart from a rule that
            # stopped running, so an empty repository still writes 1 row.
            emit("c3_job_registered_in_tags", p.repo, True, "", "resources/tags.yml")
            emit("c3_job_registered_in_notify", p.repo, True, "", "resources/tags.yml")

    for node, t in sorted(g["tasks"].items()):
        cfg = t.get("config")
        if not cfg:
            continue
        key = norm_config_path(cfg)
        rel = real_path.get(key, str(cfg).replace("\\", "/"))
        lst = ent_by_file.get(key) or []
        if not lst:
            emit("c3_source_has_producer", f"{t['job']}.{t['task']}", False,
                 f"task {t['task']} of job {t['job']} names config_path '{rel}', and no "
                 f"readable config file is at that path in the working copy. the graph "
                 f"cannot be built for this task, so the check reports FAIL and not PASS",
                 rel)
            continue
        up = reachable(g, node)
        for e in lst:
            sch = str(e.get("target_schema") or "")
            tab = str(e.get("target_table") or "")
            ds, _how = qualify(sch, tab, rel, short, by_config, p.catalog, cats)
            reads = source_reads(e, p, lns.get(key, ("", "")))
            for fq, _cols, kind in reads:
                prods = g["producers"].get(fq) or []
                if preflight:
                    cat = fq.split(".")[0] if fq.count(".") == 2 else ""
                    gap = live_gap.get(cat, "")
                    emit("c3_source_exists", ds, not gap and fq in live,
                         f"{rel} reads {fq}. "
                         + (f"the check cannot resolve its input - the catalogue read "
                            f"failed on {cat} - {gap}. it reports FAIL and not PASS"
                            if gap else
                            "information_schema holds no object of that name in this "
                            "environment. deploy the task that creates it before the load "
                            "runs"), rel)
                if not prods:
                    # no task in this bundle creates the object, so another repository owns
                    # it. only the environment can tell an external object from a missing
                    # one, and the pre-merge arm has no workspace. c3_source_exists owns the
                    # question, and it runs after the deploy.
                    emit("c3_source_has_producer", ds, True,
                         f"no task in this bundle creates {fq}. c3_source_exists judges it "
                         f"after the deploy", rel, skip=True)
                    emit("c3_producer_edge_declared", ds, True,
                         f"{fq} has no producer in this bundle", rel, skip=True)
                    emit("c3_scheduled_load_reads_manual", ds, True,
                         f"{fq} has no producer in this bundle", rel, skip=True)
                    continue
                emit("c3_source_has_producer", ds, True, "", rel)
                linked = [pr for pr in prods if pr == node or pr in up]
                if linked:
                    emit("c3_producer_edge_declared", ds, True, "", rel)
                    emit("c3_scheduled_load_reads_manual", ds, True,
                         f"{fq} is reached through a declared edge", rel, skip=True)
                    continue
                names = ", ".join(f"{a}.{b}" for a, b in prods[:3])
                emit("c3_producer_edge_declared", ds, False,
                     f"{rel} reads {fq} as a {kind}. task {t['task']} of job {t['job']} "
                     f"declares no dependency on the task that creates it - {names}. add a "
                     f"depends_on entry, or a run_job task that starts the creating job "
                     f"before this load runs", rel)
                manual = [pr for pr in prods if not g["tasks"][pr]["scheduled"]]
                if t["scheduled"] and manual:
                    m0 = manual[0]
                    emit("c3_scheduled_load_reads_manual", ds, False,
                         f"job {t['job']} runs on a schedule and reads {fq}. the only task "
                         f"that creates {fq} is {m0[1]} of job {m0[0]}, which carries no "
                         f"schedule and no edge from this load. the load fails with "
                         f"TABLE_OR_VIEW_NOT_FOUND on the first run after a fresh deploy",
                         rel)
                else:
                    emit("c3_scheduled_load_reads_manual", ds, True,
                         "the load does not run on a schedule, or a scheduled task creates "
                         "the object", rel, skip=True)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "publish"])
    ap.add_argument("--repo", default="edh-enterprise-accounting-deng")
    ap.add_argument("--preflight", action="store_true",
                    help="also check the object is in the catalogue. post deploy only")
    a = ap.parse_args()
    p = Profile.load(a.repo)

    t0 = time.time()
    rows = audit(p, a.preflight)
    n = Counter(r["status"] for r in rows)
    by_check = defaultdict(Counter)
    for r in rows:
        by_check[r["test_name"]][r["status"]] += 1

    rep = {"repo": p.repo, "layer": "c3", "n": len(rows),
           "n_pass": n["PASS"], "n_fail": n["FAIL"], "n_skip": n["SKIP"],
           "duration_s": round(time.time() - t0, 1),
           "by_check": {k: dict(v) for k, v in sorted(by_check.items())},
           "results": rows}
    p.out("layerc3.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")

    print(f"C3 - {n['PASS']} pass, {n['FAIL']} fail, {n['SKIP']} not applicable "
          f"in {rep['duration_s']}s")
    for k, v in sorted(by_check.items()):
        print(f"  {v.get('PASS', 0):5d} pass {v.get('FAIL', 0):5d} fail "
              f"{v.get('SKIP', 0):5d} n/a   {k}")
    print("->", p.out("layerc3.json"))

    if a.cmd == "publish":
        from qa_publish import publish
        run_id = f"c3_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
        pub = [{**r, "execution_point": "pre_merge", "generated_by": "qa_c3.py",
                "detail": {"layer": "c3", "config": r.get("config_file")}} for r in rows]
        print(f"published {publish(p, pub, 'static_contract', run_id)} of {len(pub)} "
              f"as run_id {run_id}")


if __name__ == "__main__":
    main()
