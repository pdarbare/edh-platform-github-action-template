"""layer 0 - static and contract audit, for any repo.

what it is. the rules the accounting experiments earned, lifted off the accounting-specific
script and driven from a profile instead, so the same audit runs against any deng repository
by naming a different one. it reads the cloned working copy and the column list that
qa_discover.py already pulled from the catalogue. it touches no data and no cluster.

    python qa_layer0.py --repo edh-enterprise-accounting-deng

the rules, each earned by an experiment rather than invented -
  key_declared                     a keyed write must declare a key the framework can read.
                                   the reader looks for primary_key. a near miss such as
                                   primay_key is silently no key at all.
  key_name_is_readable             the near miss itself, named, so it is fixable.
  key_column_exists_on_target      a declared key column must exist on the real target.
                                   registry drift is real, proven on item_coproduct.
  target_in_catalogue              a config writing a target that does not exist deploys and
                                   then fails at run time, not at review time.
  watermark_declared_on_incremental  an incremental load with no load marker replays whole.
  watermark_exists_on_target       a marker that names a column the target does not carry
                                   cannot bound anything.
  gate_value_recognised            the dq gate evaluator is an if/else, not a validated
                                   allowlist, so an unrecognised value halts by accident.
  effective_dating_matches_strategy  overwrite or type1 against a target carrying effective
                                   dating cannot maintain one current row per key.
  open_ended_sentinel_is_estate    the sentinel here is 9000-12-31, never 9999-12-31.
  single_writer_per_target         more than one config writing one target is reported as a
                                   warning, not a failure - it is legitimate in a few places
                                   and a defect in most, and only a human can tell which.
  dataset_name_resolves            the config names a schema and a table but no catalog. the
                                   name must resolve to exactly 1 catalog, or it names nothing.

the dataset name. every row carries the canonical form, catalog.schema.table in lower case.
a config declares only target_schema and target_table, so the catalog is resolved here, and
the rung of the ladder that resolved it is written into the row. an ambiguous name is labelled
unresolved-catalog.<schema>.<table>, which matches no real catalog, so it can never join to
a scope entry and can never be read as a pass.

out/<repo>.layer0.json - one row per check, same shape as layers 1 and 2, so the CI gate and
the result store read all three the same way.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from qa_repo import Profile  # noqa: E402

VALID_GATE = {"PROCESS_ALL_DATA", "PROCESS_GOOD_DATA_ONLY", "STOP_AND_FIX"}
GATE_KEYS = ("on_pass", "on_warn", "on_fail", "on_stale_results", "on_missing_policy",
             "on_missing_score")
BAD_SENTINEL = "9999-12-31"
WRONG_KEY_NAMES = ("primay_key", "primarykey", "primary_keys", "pk", "primary key")
# a whole-table write. nothing incremental, so no marker is expected and no history is kept.
WHOLE = ("overwrite", "reprocess", "type1")
EFF_MARKERS = ("effective_begin_ts", "effective_end_ts", "effective_start_ts",
               "effective_from_date", "effective_to_date")
# the label for a name that resolves to more than 1 catalog. no catalog is called this, so
# the label joins to nothing and the dataset stays unproven instead of drifting into a pass.
UNRESOLVED = "unresolved-catalog"


def entries(repo_path: Path) -> list[tuple[str, dict]]:
    """every mapping entry in the working copy, with the file it came from."""
    out = []
    for f in sorted(glob.glob(str(repo_path / "config/**/*.json"), recursive=True)):
        rel = os.path.relpath(f, repo_path).replace("\\", "/")
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception as e:
            out.append((rel, {"_unparsable": repr(e)}))
            continue
        m = d.get("silver_mapping") or d.get("mapping")
        if isinstance(m, dict):
            m = [m]
        for e in (m or []):
            out.append((rel, e))
    return out


def column_index(p: Profile) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """the catalogue as discovery found it, keyed 2 ways.

    idx    catalog.schema.table in lower case -> {cols, tt}
    short  schema.table in lower case -> the catalogs that hold a table of that name

    read rather than re-pulled. qa_discover.py already paged the catalogue, and a bare
    information_schema.columns select is silently truncated at approximately 72k rows,
    so re-deriving it here would be both slower and less correct.

    the key keeps all 3 parts. an earlier version cut the key down to schema.table, which
    threw the catalog away and made every layer 0 row unjoinable to the certification scope.
    """
    f = p.out("targets.json")
    if not f.exists():
        return {}, {}
    idx: dict[str, dict] = {}
    short: dict[str, list[str]] = {}
    for t in json.loads(f.read_text(encoding="utf-8")):
        fq = str(t["dataset"]).lower()
        idx[fq] = {"cols": {c.lower() for c in t.get("cols") or []}, "tt": t.get("tt")}
        if fq.count(".") == 2:
            cat, sch, tab = fq.split(".")
            short.setdefault(f"{sch}.{tab}", [])
            if cat not in short[f"{sch}.{tab}"]:
                short[f"{sch}.{tab}"].append(cat)
    return idx, short


def config_catalogs(p: Profile) -> dict[str, str]:
    """config file path -> the catalog the DAB task passes to it.

    this is the authority. a config file declares target_schema and target_table and never
    the catalog, because the catalog arrives as a task parameter that the bundle resolves per
    deploy target. acct_dab_inventory.py already resolved it, so it is read here rather than
    guessed. a config no job references is absent from this map, and the ladder below falls
    through to the catalogue instead.
    """
    f = p.out("dab_inventory.json")
    if not f.exists():
        return {}
    out: dict[str, str] = {}
    inv = json.loads(f.read_text(encoding="utf-8"))
    for fq, d in (inv.get("datasets") or {}).items():
        if str(fq).count(".") != 2:
            continue
        cat = str(fq).split(".")[0].lower()
        for cfg in (d.get("configs") or []):
            out[str(cfg).replace("\\", "/").lower()] = cat
    return out


def qualify(sch: str, tab: str, rel: str, short: dict[str, list[str]],
            by_config: dict[str, str], default_catalog: str,
            cats: set[str] | None = None) -> tuple[str, str]:
    """the canonical dataset name, catalog.schema.table in lower case, plus how it was found.

    the ladder, in order of authority. the first rung that answers wins.
      bundle      the DAB task that reads this config names the catalog, already substituted
      explicit    the config names a catalog that exists in this environment, and holds no
                  placeholder. a declared catalog that no environment holds is not trusted
      catalogue   exactly 1 catalog in the discovered set holds this schema.table
      ambiguous   more than 1 catalog holds it. the name is refused, not guessed
      assumed     no catalog holds it. the deploy target catalog is used so the row stays
                  addressable, and target_in_catalogue reports the absence

    the bundle outranks the config on purpose. a config file writes the catalog as a template,
    for example enterprise_{env}, and the deploy substitutes it. acct_dab_inventory.py holds
    the substituted value. taking the raw config text first produced the name
    enterprise_{env}.silver_order_management.customer_order_line_change_history, which matches
    no catalog, so a target that exists read as absent. a catalog that still carries a
    placeholder is refused for the same reason.

    the ambiguous name is deliberately not a real name. a guess here would put a verdict on
    the wrong table, which is worse than no verdict at all.
    """
    sch, tab = sch.strip().lower(), tab.strip().lower()
    cat = by_config.get(rel.replace("\\", "/").lower())
    if cat:
        # 3 accounting configs write the catalog into target_schema as well, for example
        # enterprise.gold_general_ledger. only the last segment is the schema, so the rest is
        # dropped here. keeping it produced a 4 part name that joined to nothing.
        return f"{cat}.{sch.split('.')[-1]}.{tab}", "bundle"
    if (sch.count(".") == 1 and not any(c in sch for c in "{}$%")
            and (not cats or sch.split(".")[0] in cats)):
        return f"{sch}.{tab}", "explicit"
    if sch.count(".") >= 1:
        # the declared catalog is a template the deploy substitutes, or it does not exist in
        # this environment. 173 accounting configs write the catalog "enterprise", and no
        # catalog is called that - the dev deploy sends them to enterprise_dev. taking the
        # declared text produced 173 targets that read as absent when all 173 exist.
        sch = sch.split(".")[-1]
    cands = short.get(f"{sch}.{tab}") or []
    if len(cands) == 1:
        return f"{cands[0]}.{sch}.{tab}", "catalogue"
    if len(cands) > 1:
        return f"{UNRESOLVED}.{sch}.{tab}", "ambiguous"
    return f"{default_catalog.lower()}.{sch}.{tab}", "assumed"


def audit(p: Profile) -> list[dict]:
    ents = entries(p.path)
    idx, short = column_index(p)
    cats = {k.split(".")[0] for k in idx}
    by_config = config_catalogs(p)
    rows: list[dict] = []
    writers: Counter = Counter()

    def emit(name, dataset, ok, msg, cfg=None, sev="BLOCK", skip=False):
        rows.append({"test_name": name, "dataset": dataset,
                     "status": "SKIP" if skip else ("PASS" if ok else "FAIL"),
                     "severity": sev, "message": "" if ok and not skip else msg,
                     "config_file": cfg})

    for rel, e in ents:
        if "_unparsable" in e:
            emit("config_parses", rel, False, f"config is not valid json - {e['_unparsable']}",
                 cfg=rel)
            continue
        sch = str(e.get("target_catalog") or e.get("target_schema") or "").lower()
        if e.get("target_catalog") and e.get("target_schema"):
            sch = f"{str(e['target_catalog']).lower()}.{str(e['target_schema']).lower()}"
        tab = str(e.get("target_table") or "").lower()
        fq, how = qualify(sch, tab, rel, short, by_config, p.d["catalog"], cats)
        writers[fq] += 1

        if how == "ambiguous":
            emit("dataset_name_resolves", fq, False,
                 f"the config names schema {sch} and table {tab} but no catalog, and "
                 f"{len(short.get(f'{sch}.{tab}') or [])} catalogs hold that table - "
                 f"{short.get(f'{sch}.{tab}')}. the name is refused, not guessed", cfg=rel)
        elif how == "assumed":
            emit("dataset_name_resolves", fq, True,
                 f"no catalog holds {sch}.{tab}, so the deploy target catalog "
                 f"{p.d['catalog']} is used for the label. target_in_catalogue reports the "
                 f"absence itself", cfg=rel, skip=True)
        else:
            emit("dataset_name_resolves", fq, True, "", cfg=rel)

        merge = str(e.get("merge_strategy") or "").lower()
        pk = e.get("primary_key")
        known = idx.get(fq)
        cols = known["cols"] if known else set()

        wrong = [w for w in WRONG_KEY_NAMES if w in e]
        emit("key_name_is_readable", fq, not wrong,
             f"key declared as {wrong} - the framework reads primary_key only, so this is "
             f"no key at all", cfg=rel)

        if merge in WHOLE:
            emit("key_declared", fq, True, "", cfg=rel, skip=True)
        else:
            emit("key_declared", fq, bool(pk),
                 f"strategy {merge or 'unset'} needs a key and none is declared", cfg=rel)

        emit("target_in_catalogue", fq, bool(known),
             f"config writes {fq}, which is not in {p.d['catalog']}", cfg=rel)

        if pk and known:
            missing = [c for c in pk if str(c).lower() not in cols]
            emit("key_column_exists_on_target", fq, not missing,
                 f"declared key {missing} absent from the real target", cfg=rel)
        else:
            emit("key_column_exists_on_target", fq, True, "", cfg=rel, skip=True)

        wm = e.get("watermark_column")
        if merge in WHOLE:
            emit("watermark_declared_on_incremental", fq, True, "", cfg=rel, skip=True)
        else:
            emit("watermark_declared_on_incremental", fq, bool(wm),
                 f"strategy {merge or 'unset'} is incremental and declares no load marker, "
                 f"so every run replays the whole source", cfg=rel)
        if wm and known:
            emit("watermark_exists_on_target", fq, str(wm).lower() in cols,
                 f"watermark {wm} is not a column on the real target", cfg=rel)
        else:
            emit("watermark_exists_on_target", fq, True, "", cfg=rel, skip=True)

        bad_gate = []
        for block in ("pipeline_control", "target_pipeline_control"):
            for k in GATE_KEYS:
                v = (e.get(block) or {}).get(k)
                if v is not None and str(v) not in VALID_GATE:
                    bad_gate.append(f"{block}.{k}={v}")
        emit("gate_value_recognised", fq, not bad_gate,
             f"unrecognised dq gate value {bad_gate} - the evaluator is an if/else, so this "
             f"halts by accident rather than by design", cfg=rel)

        has_eff = any(e.get(m) for m in ("effective_from_date", "effective_to_date", "is_current"))
        tgt_eff = bool(known) and any(m in cols for m in EFF_MARKERS)
        emit("effective_dating_matches_strategy", fq,
             not (merge in WHOLE and (has_eff or tgt_eff)),
             f"strategy {merge} is a whole-table write but "
             f"{'the config declares' if has_eff else 'the target carries'} effective dating, "
             f"so a single current row per key cannot be maintained", cfg=rel)

        emit("open_ended_sentinel_is_estate", fq, BAD_SENTINEL not in json.dumps(e),
             f"config carries {BAD_SENTINEL}. the open-ended sentinel in this estate is "
             f"{p.d['sentinel']}", cfg=rel)

    for fq, n in sorted(writers.items()):
        emit("single_writer_per_target", fq, n == 1,
             f"{n} configs write this target. legitimate in a few places, a defect in most, "
             f"so this is a warning a human resolves", sev="WARN")

    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "publish"])
    ap.add_argument("--repo", default="edh-enterprise-accounting-deng")
    a = ap.parse_args()
    p = Profile.load(a.repo)

    t0 = time.time()
    rows = audit(p)
    n = Counter(r["status"] for r in rows)
    by_check = defaultdict(Counter)
    for r in rows:
        by_check[r["test_name"]][r["status"]] += 1

    rep = {"repo": p.repo, "layer": 0, "n": len(rows),
           "n_pass": n["PASS"], "n_fail": n["FAIL"], "n_skip": n["SKIP"],
           "duration_s": round(time.time() - t0, 1),
           "by_check": {k: dict(v) for k, v in sorted(by_check.items())},
           "results": rows}
    p.out("layer0.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")

    print(f"layer 0 - {n['PASS']} pass, {n['FAIL']} fail, {n['SKIP']} not applicable "
          f"in {rep['duration_s']}s")
    for k, v in sorted(by_check.items(), key=lambda x: -x[1]["FAIL"]):
        if v["FAIL"]:
            print(f"  {v['FAIL']:5d} FAIL  {k}")
    print("->", p.out("layer0.json"))

    if a.cmd == "publish":
        from qa_publish import publish
        run_id = f"layer0_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
        pub = [{**r, "execution_point": "pre_deploy", "generated_by": "qa_layer0.py",
                "detail": {"layer": 0, "config": r.get("config_file")}} for r in rows]
        print(f"published {publish(p, pub, 'static_contract', run_id)} of {len(pub)} "
              f"as run_id {run_id}")


if __name__ == "__main__":
    main()
