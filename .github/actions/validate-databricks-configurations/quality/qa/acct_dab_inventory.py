"""resolve every asset a deng DAB deploys. repo agnostic.

reads resources/*.yml, walks each job task, resolves what it writes and what it reads,
and substitutes every ${var.*} using the deploy target's own variable block from
databricks.yml - so a source like enterprise_external_${var.cdqct_source}.qctdm.x becomes
a real, checkable name instead of an unresolvable template.

    python acct_dab_inventory.py                                   # accounting, dev
    python acct_dab_inventory.py --repo <repo> --target stg

output - out/<repo>.dab_inventory.json, plus the legacy out/acct_dab_inventory.json path
for the accounting default so nothing downstream breaks.

read only against the repo working copy. no databricks call.
"""
import argparse, json, os, re, sys, glob
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from qa_repo import Profile  # noqa: E402

try:
    import yaml
except ImportError:
    sys.exit("pyyaml missing - pip install pyyaml")

_ap = argparse.ArgumentParser()
_ap.add_argument("--repo", default="edh-enterprise-accounting-deng")
_ap.add_argument("--target", default=None)
_A = _ap.parse_args()

P = Profile.load(_A.repo)
TARGET = _A.target or P.d["target"]
REPO = str(P.path).replace("\\", "/")
OUT = str(P.out("dab_inventory.json"))
LEGACY_OUT = (str(Path(OUT).parent / "acct_dab_inventory.json")
              if _A.repo == "edh-enterprise-accounting-deng" and TARGET == "dev" else None)


def sub(s):
    """resolve ${var.*} against the deploy target. leaves an unknown reference verbatim."""
    return P.resolve(s, TARGET) if isinstance(s, str) else s


# the value the deploy substitutes for {env} in sql text, for THIS target. every resources
# yml sets the sql runner job parameter env to ${var.env}, so the target's own env variable
# is the authority. an earlier version hard coded "dev" here, which named every sql target
# enterprise_dev on tst, stg and prd. see 48_target_matrix.
ENV = str(P.env)


def norm(p):
    return os.path.normpath(p).replace("\\", "/")


def rel(p):
    return norm(os.path.relpath(p, REPO))


def load_cfg(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {e}"}


def unwrap(cfg):
    """configs wrap the mapping under a single <layer>_mapping key. return (wrapper_key, mapping)."""
    if not isinstance(cfg, dict):
        return None, {}
    keys = [k for k in cfg.keys() if k.endswith("_mapping")]
    if len(keys) == 1 and isinstance(cfg[keys[0]], dict):
        return keys[0], cfg[keys[0]]
    return None, cfg


def cfg_target(m):
    for k in ("target_table", "targetTable", "table_name"):
        v = m.get(k)
        if isinstance(v, str) and v:
            return v
    tgt = m.get("target") if isinstance(m.get("target"), dict) else None
    if tgt:
        for k in ("table", "table_name", "name"):
            if isinstance(tgt.get(k), str):
                return tgt[k]
    return None


def main():
    jobs = {}
    yml_files = sorted(glob.glob(os.path.join(REPO, "resources", "**", "*.yml"), recursive=True))
    parse_errors = []
    for yf in yml_files:
        try:
            with open(yf, "r", encoding="utf-8") as f:
                doc = yaml.safe_load(f)
        except Exception as e:
            parse_errors.append({"file": rel(yf), "err": f"{type(e).__name__}: {e}"[:200]})
            continue
        if not isinstance(doc, dict):
            continue
        res = doc.get("resources") or {}
        for jkey, jdef in (res.get("jobs") or {}).items():
            if not isinstance(jdef, dict):
                continue
            entry = {
                "job_key": jkey,
                "name": jdef.get("name") or jkey,
                "yml": rel(yf),
                "layer": rel(yf).split("/")[1] if "/" in rel(yf) else "",
                "has_schedule": bool(jdef.get("schedule") or jdef.get("trigger")),
                "schedule": jdef.get("schedule"),
                "trigger": jdef.get("trigger"),
                "timeout_seconds": jdef.get("timeout_seconds"),
                "email_notifications": jdef.get("email_notifications"),
                "job_clusters": [],
                "tasks": [],
            }
            for jc in (jdef.get("job_clusters") or []):
                nc = (jc or {}).get("new_cluster") or {}
                entry["job_clusters"].append({
                    "key": (jc or {}).get("job_cluster_key"),
                    "spark_version": nc.get("spark_version"),
                    "node_type_id": nc.get("node_type_id"),
                    "autotermination_minutes": nc.get("autotermination_minutes"),
                    "autoscale": nc.get("autoscale"),
                    "num_workers": nc.get("num_workers"),
                })
            for t in (jdef.get("tasks") or []):
                if not isinstance(t, dict):
                    continue
                tk = {
                    "task_key": t.get("task_key"),
                    "depends_on": [d.get("task_key") for d in (t.get("depends_on") or []) if isinstance(d, dict)],
                    "kind": None,
                    "notebook": None,
                    "config_path": None,
                    "sql_script_path": None,
                    "source_catalog": None,
                    "source_schema": None,
                    "target_catalog": None,
                    "target_schema": None,
                    "job_cluster_key": t.get("job_cluster_key"),
                    "existing_cluster_id": t.get("existing_cluster_id"),
                    "environment_key": t.get("environment_key"),
                    "timeout_seconds": t.get("timeout_seconds"),
                }
                nb = t.get("notebook_task") or {}
                if nb:
                    tk["kind"] = "notebook"
                    tk["notebook"] = nb.get("notebook_path")
                    bp = nb.get("base_parameters") or {}
                    for k in ("config_path", "sql_script_path", "source_catalog", "source_schema",
                              "target_catalog", "target_schema"):
                        if k in bp:
                            tk[k] = bp[k]
                    tk["base_parameters"] = bp
                elif t.get("sql_task"):
                    tk["kind"] = "sql"
                    tk["sql_task"] = t.get("sql_task")
                elif t.get("python_wheel_task"):
                    tk["kind"] = "wheel"
                    tk["wheel"] = t.get("python_wheel_task")
                elif t.get("spark_python_task"):
                    tk["kind"] = "spark_python"
                    tk["spark_python"] = t.get("spark_python_task")
                elif t.get("run_job_task"):
                    tk["kind"] = "run_job"
                    tk["run_job"] = t.get("run_job_task")
                else:
                    tk["kind"] = "other"
                entry["tasks"].append(tk)
            jobs[jkey] = entry

    # resolve config-driven tasks to their target table
    datasets = {}
    sql_dirs = {}
    for jkey, j in jobs.items():
        for t in j["tasks"]:
            cp = t.get("config_path")
            if cp:
                # ../../config/silver/coa/currency.json relative to the yml's directory
                base = os.path.dirname(os.path.join(REPO, j["yml"]))
                p = norm(os.path.join(base, cp))
                t["config_file"] = rel(p) if os.path.exists(p) else None
                t["config_exists"] = os.path.exists(p)
                if t["config_exists"]:
                    wrapper, m = unwrap(load_cfg(p))
                    tbl = cfg_target(m)
                    t["target_table"] = tbl
                    t["mapping_kind"] = wrapper
                    t["merge_strategy"] = m.get("merge_strategy")
                    t["primary_key"] = m.get("primary_key")
                    t["watermark"] = m.get("watermark_column") or m.get("watermark")
                    t["is_incremental"] = m.get("is_incremental")
                    t["tracking_columns"] = m.get("tracking_columns")
                    t["effective_to_date"] = m.get("effective_to_date")
                    t["is_current"] = m.get("is_current")
                    srcs = []
                    for s in (m.get("source_tables") or []):
                        if isinstance(s, dict) and s.get("name"):
                            srcs.append(f'{s.get("schema") or t.get("source_schema")}.{s["name"]}')
                    t["source_tables"] = srcs
                    tc = str(t.get("target_catalog") or "")
                    ts = str(m.get("target_schema") or t.get("target_schema") or "")
                    if tbl and ts:
                        fq = sub(f"{tc}.{ts}.{tbl}")
                        t["fq_target"] = fq
                        d = datasets.setdefault(fq, {
                            "fq_target": fq, "configs": [], "jobs": [], "tasks": [],
                            "merge_strategies": [], "keys": [], "layer_dirs": [],
                            "sources": [], "watermarks": [],
                        })
                        d["configs"].append(rel(p))
                        if j["name"] not in d["jobs"]:
                            d["jobs"].append(j["name"])
                        d["tasks"].append(f'{j["name"]}::{t["task_key"]}')
                        ms = m.get("merge_strategy")
                        if ms and ms not in d["merge_strategies"]:
                            d["merge_strategies"].append(ms)
                        pk = m.get("primary_key")
                        if isinstance(pk, list) and pk and pk not in d["keys"]:
                            d["keys"].append(pk)
                        wmk = t["watermark"]
                        if wmk and wmk not in d["watermarks"]:
                            d["watermarks"].append(wmk)
                        for s in srcs:
                            sfq = sub(f'{t.get("source_catalog") or ""}.{s}')
                            if sfq not in d["sources"]:
                                d["sources"].append(sfq)
                        ld = rel(p).split("/")[1] if "/" in rel(p) else ""
                        if ld and ld not in d["layer_dirs"]:
                            d["layer_dirs"].append(ld)
            sp = t.get("sql_script_path")
            if sp:
                m = re.sub(r"^\$\{workspace\.root_path\}/files/", "", str(sp)).rstrip("/")
                p = norm(os.path.join(REPO, m))
                files = []
                if os.path.isdir(p):
                    files = sorted(rel(x) for x in glob.glob(os.path.join(p, "*.sql")))
                elif os.path.exists(p):
                    files = [rel(p)]
                t["sql_files"] = files
                t["sql_path_kind"] = "dir" if os.path.isdir(p) else ("file" if os.path.exists(p) else "missing")
                sql_dirs.setdefault(m, {"path": m, "kind": t["sql_path_kind"], "n_files": len(files),
                                        "files": files, "jobs": []})
                if j["name"] not in sql_dirs[m]["jobs"]:
                    sql_dirs[m]["jobs"].append(j["name"])

    # sql-driven targets. the generic_sql_runner executes a whole directory, so every write
    # statement inside a referenced .sql file is a deployed asset in its own right.
    WRITE_RE = re.compile(
        r"\b(create\s+or\s+replace\s+table|create\s+table\s+if\s+not\s+exists|create\s+table|"
        r"insert\s+overwrite(?:\s+table)?|insert\s+into(?:\s+table)?|merge\s+into|update|delete\s+from|"
        r"create\s+or\s+replace\s+view|truncate\s+table)\s+([a-z0-9_${}.]+)", re.I)
    sql_targets = {}
    for sd in sql_dirs.values():
        for rf_ in sd["files"]:
            fp = os.path.join(REPO, rf_)
            try:
                txt = open(fp, "r", encoding="utf-8-sig", errors="replace").read()
            except Exception:
                continue
            body = re.sub(r"--[^\n]*", " ", txt)
            body = re.sub(r"/\*.*?\*/", " ", body, flags=re.S)
            for verb, tbl in WRITE_RE.findall(body):
                fq = sub(tbl.strip().strip(";")).replace("${env}", ENV).replace("{env}", ENV)
                if fq.count(".") < 2:
                    continue
                e = sql_targets.setdefault(fq, {"fq_target": fq, "verbs": [], "files": [], "jobs": []})
                v = " ".join(verb.lower().split())
                if v not in e["verbs"]:
                    e["verbs"].append(v)
                if rf_ not in e["files"]:
                    e["files"].append(rf_)
                for jn in sd["jobs"]:
                    if jn not in e["jobs"]:
                        e["jobs"].append(jn)

    # every config in the repo, and which are orphaned (not referenced by any resource)
    all_cfg = sorted(rel(p) for p in glob.glob(os.path.join(REPO, "config", "**", "*.json"), recursive=True))
    referenced = set()
    for j in jobs.values():
        for t in j["tasks"]:
            if t.get("config_file"):
                referenced.add(t["config_file"])
    orphan_cfg = [c for c in all_cfg if c not in referenced]

    all_sql = sorted(rel(p) for p in glob.glob(os.path.join(REPO, "src", "**", "*.sql"), recursive=True))
    ref_sql = set()
    for d in sql_dirs.values():
        ref_sql.update(d["files"])
    orphan_sql = [s for s in all_sql if s not in ref_sql]

    inv = {
        "repo": f'{P.d["org"]}/{P.repo}',
        "bundle": P.bundle,
        "target": TARGET,
        "variables": P.variables(TARGET),
        "branch": "develop",
        "n_yml": len(yml_files),
        "n_jobs": len(jobs),
        "n_tasks": sum(len(j["tasks"]) for j in jobs.values()),
        "n_scheduled_jobs": sum(1 for j in jobs.values() if j["has_schedule"]),
        "n_jobs_with_email": sum(1 for j in jobs.values() if j.get("email_notifications")),
        "n_config_files": len(all_cfg),
        "n_config_referenced": len(referenced),
        "n_config_orphan": len(orphan_cfg),
        "n_sql_files": len(all_sql),
        "n_sql_referenced": len(ref_sql),
        "n_sql_orphan": len(orphan_sql),
        "n_datasets": len(datasets),
        "n_sql_targets": len(sql_targets),
        "task_kinds": {},
        "jobs": jobs,
        "datasets": datasets,
        "sql_dirs": sql_dirs,
        "sql_targets": sql_targets,
        "orphan_configs": orphan_cfg,
        "orphan_sql": orphan_sql,
        "parse_errors": parse_errors,
    }
    for j in jobs.values():
        for t in j["tasks"]:
            inv["task_kinds"][t["kind"]] = inv["task_kinds"].get(t["kind"], 0) + 1

    # every ${var.*} that survived substitution is a real gap, reported not hidden
    unres = sorted({x for d in datasets.values() for x in d["sources"] if "${" in x}
                   | {x for x in sql_targets if "${" in x}
                   | {x for x in datasets if "${" in x})
    inv["n_unresolved_refs"] = len(unres)
    inv["unresolved_refs"] = unres[:200]

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(inv, f, indent=1)
    if LEGACY_OUT:
        with open(LEGACY_OUT, "w", encoding="utf-8") as f:
            json.dump(inv, f, indent=1)

    print(json.dumps({k: v for k, v in inv.items()
                      if k not in ("jobs", "datasets", "sql_dirs", "sql_targets",
                                   "orphan_configs", "orphan_sql", "unresolved_refs",
                                   "variables")}, indent=1))
    print("multi-writer targets -", sum(1 for d in datasets.values() if len(set(d["configs"])) > 1))
    print("targets written by more than 1 job -", sum(1 for d in datasets.values() if len(d["jobs"]) > 1))
    print("out ->", OUT)


if __name__ == "__main__":
    main()
