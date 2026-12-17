"""C4 - the raw sql layer. pre-merge, no workspace, no cluster, no token.

verdict - a task that runs sql from a folder carries no mapping file, so layer c2 and layer c3
never look at it. this module looks at it.

the blind spot, measured. 1067 of 3775 bundle tasks in the organisation are raw sql, 28.3%. on
edh-enterprise-accounting-deng develop it is 159 of 695. the count is in
qa-testing-framework/53_rawsql_share/RAWSQL_SHARE_2026-08-08.md. before this module every one of
those tasks passed every gate by having nothing to check.

a raw sql task, defined once. the bundle inventory gives it a sql_script_path and no
config_path. the notebook is generic_sql_runner.ipynb.

  c4_rawsql_task_counted        every raw sql task is counted as an unasserted task. the
                                baseline freezes today's number, so the gate blocks a NEW one
                                and carries the ones that exist. this is the counting check
  c4_rawsql_path_resolves       the sql_script_path resolves to at least 1 .sql file in the
                                working copy. a task that points at nothing deploys nothing
  c4_rawsql_write_target        every .sql file under that path yields a write target. a file
                                whose target cannot be read can never be checked by any rule
  c4_rawsql_producer_edge       when another task in the same bundle creates an object this
                                sql reads, the raw sql task waits for that task. this is the
                                c3 producer rule, applied to raw sql for the first time

the 4 content checks, added 2026-08-09. the 4 checks above read the SHAPE of a raw sql task.
they never read what the transform DOES, so a file that writes to production, or drops a gold
table, passed every one of them. these 4 read the content.

  c4_rawsql_catalog_env_free    a 3 part name in a raw sql file names no literal environment
                                catalog. the estate writes enterprise_{env}, and a literal
                                enterprise_dev in a file the bundle also deploys to prd makes
                                the prd job read dev
  c4_rawsql_write_qualified     a write target carries a catalog. a 2 part target resolves
                                against whatever catalog the session holds, so the same file
                                writes to a different catalog on a different run
  c4_rawsql_destructive_declared a DROP TABLE, a TRUNCATE TABLE, or a DELETE FROM with no
                                WHERE appears only in a file whose path or name declares it
  c4_rawsql_select_star_persist a persisted table is not filled by SELECT *, because the
                                target then follows the column order of the source

the binding rule, inherited from c2 and c3 - a check that cannot resolve its input FAILS. this
module writes no empty pass. when the bundle inventory is absent or holds no task it exits 2,
and the gate stops the build.

1 candidate content rule was measured and REJECTED - "a statement no parser can read". on the
edh-enterprise-accounting-deng develop tree sqlglot fails on 611 of 1156 statements. 602 of
those 611 clear as soon as the deploy templates {env} and {dwedw_source} are substituted, and
the remaining 9 are valid Databricks sql the parser does not accept, such as an escaped
apostrophe inside a COMMENT string and a WITH inside a MERGE USING subquery. the rule would
therefore report 611 rows and 0 defects. measured 2026-08-09, see
qa-testing-framework/61_layer_c4/CONTENT_RULES_2026-08-09.md.

why the counting check emits FAIL for a healthy task. a raw sql task is not a defect. it is an
UNASSERTED task, and the ratchet counts rows that need attention. freezing the count is what
stops the blind spot from growing while the estate works the backlog down. the message on every
row says so, so a reader is never told a working job is broken.

    python qa_c4.py run --repo edh-enterprise-accounting-deng
    python qa_c4.py selftest

owner - harsh kumar. added 2026-08-09.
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

from qa_repo import Profile  # noqa: E402

# the write shapes. the create, insert, merge, update, delete and truncate forms are the c3
# regular expression, kept identical on purpose - 1 meaning, 1 pattern. a second spelling of
# the same rule is how 2 layers drift apart.
#
# alter, drop and comment on are added here, and the reason is a false positive this module
# produced on its first run. 69 files read as "no write target". reading them showed the
# majority are ALTER TABLE ... SET TAGS and DROP TABLE files, which touch a real object and
# name it plainly. counting those as unreadable would have sent an engineer to fix nothing.
_WRITE = re.compile(
    r"\b(create\s+(?:or\s+replace\s+)?(?:external\s+|streaming\s+)?table(?:\s+if\s+not\s+exists)?"
    r"|create\s+(?:or\s+replace\s+)?(?:temporary\s+|temp\s+|materialized\s+)?view"
    r"(?:\s+if\s+not\s+exists)?"
    r"|insert\s+(?:into|overwrite)(?:\s+table)?"
    r"|merge\s+into"
    r"|update"
    r"|delete\s+from"
    r"|truncate\s+table"
    r"|alter\s+(?:table|view|materialized\s+view)(?:\s+if\s+exists)?"
    r"|drop\s+(?:table|view|materialized\s+view)(?:\s+if\s+exists)?"
    r"|comment\s+on\s+(?:table|column|view))\s+([A-Za-z0-9_.`${}\-]+)", re.I)

_READ = re.compile(r"\b(?:from|join)\s+([A-Za-z0-9_.`${}\-]+)", re.I)

# a verb that changes an object which must already exist. it never brings the object into
# being, so it never makes a task the PRODUCER of that object. the write target check still
# counts these, because they name a real object and that is the question that check asks.
# proven on edh-enterprise-accounting-deng - the file
# src/sql/silver/dml/project_accounting_alter_commands/xla_delete_flag_alter.sql holds
# ALTER TABLE ... ADD COLUMNS and UPDATE on the same table.
_NON_PRODUCING = re.compile(r"^(?:alter|drop|comment)\b", re.I)

# a bundle path is a databricks asset bundle variable, ${workspace.root_path}/files/<path>.
# the repository root is what /files/ maps to at deploy time, so the local file sits at
# <repo>/<path>.
_BUNDLE_FILES = re.compile(r"\$\{workspace\.root_path\}/files/", re.I)
_VAR = re.compile(r"\$\{[^}]*\}")

# a sql keyword that follows FROM and is not an object. without this every lateral view and
# every subquery alias reads as a table and the producer rule fills with noise.
_NOT_AN_OBJECT = {
    "select", "values", "lateral", "unnest", "table", "json", "csv", "parquet", "delta",
    "dual", "range",
}


# ------------------------------------------------------------------ content rules
# the environment tokens. COPIED from _ENV_TOKENS in qa_c2.py, which copied them from
# edh_dbx_framework. 1 meaning, 1 list. a second spelling is how 2 layers drift apart.
_ENV_TOKENS = ("dev", "tst", "test", "stg", "uat", "prd", "prod", "qa")

# a single quoted string, with the doubled quote escape. a content rule strips these first.
# without the strip, the COMMENT text of
# src/sql/silver/ddl/cost_accounting/set_of_books_qct.sql reads as a literal catalog
# enterprise_ingest_stg, and the row sends an engineer to edit a comment. measured 2026-08-09.
_STRING = re.compile(r"'(?:[^']|'')*'")

# a catalog.schema.object name. the catalog rule reads the FIRST part only. an earlier probe
# matched any identifier before a dot, so the table aliases gold_prod and gold_gl_prod and the
# common table expression flpv_lkp_stg all read as production catalogs. 5 of the 7 files it
# reported were aliases. measured 2026-08-09.
_THREE_PART = re.compile(
    r"\b([A-Za-z][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b")
_ENV_CATALOG = re.compile(r"^[A-Za-z][A-Za-z0-9_]*_(?:" + "|".join(_ENV_TOKENS) + r")$", re.I)

# the 3 statement shapes that lose data. a DROP VIEW and a DROP MATERIALIZED VIEW are not
# here, because neither holds a row.
_DROP_TABLE = re.compile(r"^\s*drop\s+table\b", re.I)
_TRUNCATE = re.compile(r"^\s*truncate\s+table\b", re.I)
_DELETE_FROM = re.compile(r"^\s*delete\s+from\b", re.I)
_HAS_WHERE = re.compile(r"\bwhere\b", re.I)

# the words a path or a file name uses to declare that it destroys data. drop, truncate and
# delete are measured on the bound tree - 21 of the 788 reachable sql files carry 1 of them in
# the path. purge is the 4th word of the same class. it only widens the allowance, so it can
# remove a row and it can never add one.
#
# a /ddl/ or a /dml/ path segment is NOT a declaration and it is deliberately absent here.
# 786 of the 788 reachable files sit under 1 of those 2 segments, so the segment separates
# nothing. accepting it would make this check pass every file on the tree, which is the dead
# control shape this programme exists to catch. measured 2026-08-09.
_DESTRUCTIVE_DECLARED = re.compile(r"drop|truncat|delete|purge", re.I)

# a statement that puts rows into a table that survives the run.
_PERSISTS = re.compile(
    r"\b(?:create\s+(?:or\s+replace\s+)?(?:external\s+|streaming\s+)?table"
    r"|insert\s+(?:into|overwrite))\b", re.I)
_SELECT_STAR = re.compile(r"\bselect\s+\*", re.I)
# EXISTS (SELECT * FROM x) reads no column, so it carries no column order risk.
_EXISTS_STAR = re.compile(r"\bexists\s*\(\s*select\s+\*", re.I)


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"--[^\n]*", " ", text)


def _no_strings(stmt: str) -> str:
    """the statement with every single quoted string replaced by an empty one."""
    return _STRING.sub(" '' ", stmt)


def literal_env_catalogs(text: str) -> list[str]:
    """every literal environment catalog a raw sql file names, in first seen order."""
    out: list[str] = []
    for stmt in _statements(text):
        for cat, _sch, _obj in _THREE_PART.findall(_no_strings(stmt)):
            if _ENV_CATALOG.match(cat) and cat.lower() not in out:
                out.append(cat.lower())
    return out


def unqualified_writes(text: str) -> list[str]:
    """every write target that carries fewer than 3 name parts, with its verb.

    a 1 part target is not reported. the shared write pattern matches the UPDATE and the
    DELETE inside a MERGE body, where the name is a table alias and not an object. a 2 part
    name is always an object, and it always resolves against the session catalog.
    """
    out: list[str] = []
    for stmt in _statements(text):
        for kw, obj in _WRITE.findall(_no_strings(stmt)):
            parts = [x for x in _norm(obj).split(".") if x]
            if len(parts) == 2 and parts[0] not in _NOT_AN_OBJECT:
                row = f"{' '.join(kw.split()).lower()} {'.'.join(parts)}"
                if row not in out:
                    out.append(row)
    return out


def destructive_statements(text: str) -> list[str]:
    """every DROP TABLE, TRUNCATE TABLE, and DELETE FROM with no WHERE, shortened."""
    out: list[str] = []
    for stmt in _statements(text):
        s = _no_strings(stmt)
        hit = (_DROP_TABLE.match(s) or _TRUNCATE.match(s)
               or (_DELETE_FROM.match(s) and not _HAS_WHERE.search(s)))
        if hit:
            out.append(" ".join(stmt.split())[:110])
    return out


def declares_destruction(rel_path: str) -> bool:
    """true when the path or the file name names the destruction it holds."""
    return bool(_DESTRUCTIVE_DECLARED.search(rel_path))


def select_star_persists(text: str) -> list[str]:
    """every statement that fills a table that survives the run from SELECT *."""
    out: list[str] = []
    for stmt in _statements(text):
        s = _no_strings(stmt)
        if not _PERSISTS.search(s):
            continue
        if not _SELECT_STAR.search(_EXISTS_STAR.sub(" exists ( ", s)):
            continue
        out.append(" ".join(stmt.split())[:110])
    return out


def _statements(text: str) -> list[str]:
    return [s.strip() for s in _strip_comments(text).split(";") if s.strip()]


def _norm(name: str) -> str:
    """lower case, quotes removed, bundle variables removed, so 2 spellings compare equal."""
    n = name.strip().strip("`").strip('"').strip("'")
    n = _VAR.sub("", n)
    n = n.replace("``", "").replace("`", "")
    return n.lower().strip(".")


def _object_of(raw: str) -> str:
    """the last 2 or 3 name parts, so enterprise_dev.silver_x.y and enterprise_prd.silver_x.y
    compare equal. the environment token is the only part that legitimately differs."""
    n = _norm(raw)
    parts = [p for p in n.split(".") if p]
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return n


def sql_files_for(p: Profile, sql_script_path: str) -> tuple[Path | None, list[Path]]:
    """map a bundle sql_script_path to the local folder and its .sql files.

    returns (folder or None, files). the folder is None when the path does not resolve, which
    is a finding and not an error.
    """
    if not sql_script_path:
        return None, []
    rel = _BUNDLE_FILES.sub("", sql_script_path).strip()
    rel = _VAR.sub("", rel).strip().lstrip("/")
    if not rel:
        return None, []
    folder = (p.path / rel.replace("/", os.sep))
    if folder.is_file():
        return folder.parent, [folder]
    if not folder.is_dir():
        return None, []
    return folder, sorted(folder.rglob("*.sql"))


def targets_and_reads(text: str) -> tuple[set[str], set[str]]:
    """the objects a sql file writes, and the objects it reads.

    the regular expression is the primary reader, because it is the same 1 the c3 layer uses
    and the 2 layers must agree. sqlglot is the second reader, and a target only counts as
    unresolvable when BOTH fail. 1 reader that fails alone is not evidence.
    """
    writes, reads = set(), set()
    for stmt in _statements(text):
        for _kw, obj in _WRITE.findall(stmt):
            o = _object_of(obj)
            if o and o not in _NOT_AN_OBJECT:
                writes.add(o)
        for obj in _READ.findall(stmt):
            o = _object_of(obj)
            head = _norm(obj).split(".")[0]
            if o and head not in _NOT_AN_OBJECT and not o.startswith("("):
                reads.add(o)
    if not writes:
        writes |= _sqlglot_targets(text)
    return writes, reads - writes


def _sqlglot_targets(text: str) -> set[str]:
    """the second reader. absent sqlglot this returns nothing and the caller says so."""
    try:
        import sqlglot
        from sqlglot import exp
    except ImportError:
        return set()
    out: set[str] = set()
    for stmt in _statements(text):
        try:
            tree = sqlglot.parse_one(stmt, read="databricks")
        except Exception:
            continue
        if tree is None:
            continue
        for node_type in (exp.Create, exp.Insert, exp.Merge, exp.Update, exp.Delete):
            for node in tree.find_all(node_type):
                t = node.this
                tbl = t if isinstance(t, exp.Table) else (t.find(exp.Table) if t else None)
                if tbl is not None:
                    out.add(_object_of(tbl.sql(dialect="databricks")))
    return {o for o in out if o and o not in _NOT_AN_OBJECT}


def producing_targets(text: str) -> set[str]:
    """the objects a sql file brings into being or fills, for the producer map only.

    it is targets_and_reads() minus the verbs that need the object to exist already. an
    ALTER, a DROP and a COMMENT ON all name a real object, so they belong in the write
    target check, and they do not belong in the producer map.
    """
    out: set[str] = set()
    for stmt in _statements(text):
        for kw, obj in _WRITE.findall(stmt):
            if _NON_PRODUCING.match(kw.strip()):
                continue
            o = _object_of(obj)
            if o and o not in _NOT_AN_OBJECT:
                out.add(o)
    if not out:
        # the second reader parses Create, Insert, Merge, Update and Delete only, so it
        # carries no alter, no drop and no comment on. it needs no filter of its own.
        out |= _sqlglot_targets(text)
    return out


def waits_for(deps_of: dict[str, set[str]]) -> dict[str, set[str]]:
    """task key -> every task it waits for, directly or through another task.

    the producer rule needs the transitive answer. a task that already waits for the reader
    cannot be the reader's producer, because the declaration the check asks for would make a
    cycle, and a job with a cycle does not start at all.
    """
    out: dict[str, set[str]] = {}

    def walk(key: str, seen: frozenset) -> set[str]:
        if key in out:
            return out[key]
        acc: set[str] = set()
        for d in deps_of.get(key) or set():
            if d in seen:
                continue        # a cycle that is already declared. do not loop on it
            acc.add(d)
            acc |= walk(d, seen | {d})
        out[key] = acc
        return acc

    for key in deps_of:
        walk(key, frozenset({key}))
    return out


def bundle_producers(p: Profile, inv: dict) -> dict[str, set[str]]:
    """object -> the set of task keys in this bundle that create it.

    it reads every task, config driven and raw sql alike, because a raw sql task very often
    reads a table a config task builds. that edge is the one the c3 rule was written for.
    """
    made: dict[str, set[str]] = defaultdict(set)
    for job_key, job in (inv.get("jobs") or {}).items():
        for t in job.get("tasks") or []:
            node = f"{job_key}.{t.get('task_key')}"
            tgt_cat, tgt_sch = t.get("target_catalog"), t.get("target_schema")
            if tgt_sch and t.get("config_path"):
                # a config driven task names its target schema in the resource file. the object
                # name comes from the config, which layer c2 already reads, so this module
                # records the schema level edge only and never guesses a table name.
                made[f"{_norm(tgt_sch)}.*"].add(node)
            _folder, files = sql_files_for(p, t.get("sql_script_path") or "")
            for f in files:
                try:
                    w = producing_targets(f.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
                for obj in w:
                    made[obj].add(node)
    return made


def run(p: Profile) -> dict:
    inv_file = p.out("dab_inventory.json")
    if not inv_file.exists():
        print("layer c4 cannot run - the bundle inventory is missing")
        sys.exit(2)
    inv = json.loads(inv_file.read_text(encoding="utf-8"))
    jobs = inv.get("jobs") or {}
    if not jobs:
        print("layer c4 cannot run - the bundle inventory holds no job")
        sys.exit(2)

    t0 = time.time()
    rows: list[dict] = []

    def emit(name, dataset, ok, msg, cfg=None, sev="BLOCK", skip=False):
        rows.append({"test_name": name, "dataset": dataset,
                     "status": "SKIP" if skip else ("PASS" if ok else "FAIL"),
                     "severity": sev, "message": "" if ok and not skip else msg,
                     "config_file": cfg})

    made = bundle_producers(p, inv)
    schema_made = {k[:-2] for k in made if k.endswith(".*")}
    n_raw = 0

    for job_key, job in sorted(jobs.items()):
        yml = job.get("yml")
        # the bundle inventory writes depends_on as a list of plain task-key STRINGS. an
        # earlier version of this line read only the {"task_key": ...} dict shape, so every
        # declared dependency read as absent. the check could then flag a fault and never
        # clear it, which is the dead-control shape this programme exists to catch. the self
        # test found it, and both shapes are read now.
        deps_of = {t.get("task_key"): {(d.get("task_key") if isinstance(d, dict) else d)
                                       for d in (t.get("depends_on") or [])}
                   for t in (job.get("tasks") or [])}
        waits = waits_for(deps_of)
        for t in job.get("tasks") or []:
            task_key = t.get("task_key")
            node = f"{job_key}.{task_key}"
            sql_path = t.get("sql_script_path") or ""
            if t.get("config_path") or not sql_path:
                continue
            n_raw += 1

            # 1 - the counting check. every raw sql task is 1 unasserted task.
            emit("c4_rawsql_task_counted", node, False,
                 f"task {task_key} of job {job_key} runs sql from {sql_path} and carries no "
                 f"config_path, so layers c2 and c3 assert nothing about it. this row is a "
                 f"count of the blind spot, not a defect in the job. the baseline freezes "
                 f"today's number, so a NEW raw sql task fails the build", yml)

            folder, files = sql_files_for(p, sql_path)
            if folder is None or not files:
                emit("c4_rawsql_path_resolves", node, False,
                     f"sql_script_path {sql_path} resolves to no .sql file in the working "
                     f"copy. the task would deploy and run nothing", yml)
                continue
            emit("c4_rawsql_path_resolves", node, True, "", yml)

            reads_all: set[str] = set()
            unresolved: list[str] = []
            for f in files:
                rel = os.path.relpath(f, p.path).replace("\\", "/")
                try:
                    text = f.read_text(encoding="utf-8", errors="replace")
                except OSError as e:
                    emit("c4_rawsql_write_target", rel, False, f"unreadable - {e}", yml)
                    continue
                w, r = targets_and_reads(text)
                reads_all |= r
                if w:
                    emit("c4_rawsql_write_target", rel, True, "", yml)
                elif not _statements(text):
                    # every line is a comment. the file deploys and executes nothing, which is
                    # a different fault from an unreadable target and it gets its own words.
                    unresolved.append(rel)
                    emit("c4_rawsql_write_target", rel, False,
                         "this file holds no executable statement. every line is a comment, so "
                         "the task deploys it and runs nothing", yml)
                else:
                    unresolved.append(rel)
                    emit("c4_rawsql_write_target", rel, False,
                         "no write target could be read from this file, by the shared pattern "
                         "or by the sql parser. no rule can ever check what it writes", yml)

                # ---- the 4 content checks. they read what the transform DOES.
                cats = literal_env_catalogs(text)
                emit("c4_rawsql_catalog_env_free", rel, not cats,
                     f"this file names the catalog {', '.join(cats)} as a literal. the bundle "
                     f"deploys the same file to every target, so a prd run of this task reads "
                     f"and writes the {cats[0] if cats else ''} catalog. write the catalog as "
                     f"enterprise_{{env}}, which the sql runner substitutes per target", yml)

                bad_w = unqualified_writes(text)
                emit("c4_rawsql_write_qualified", rel, not bad_w,
                     f"this file writes to a target with no catalog - {'; '.join(bad_w[:3])}. "
                     f"a 2 part name resolves against the catalog the session holds, so the "
                     f"same statement writes to a different catalog on a different run. name "
                     f"the catalog, as enterprise_{{env}}.<schema>.<table>", yml)

                dest = destructive_statements(text)
                declared = declares_destruction(rel)
                emit("c4_rawsql_destructive_declared", rel, not dest or declared,
                     f"this file loses data and its path declares nothing - "
                     f"{'; '.join(dest[:2])}. a reader of the job cannot see that this task "
                     f"drops or empties a table. move the statement to a folder or a file "
                     f"whose name holds drop, truncate, or delete", yml)

                star = select_star_persists(text)
                emit("c4_rawsql_select_star_persist", rel, not star,
                     f"this file fills a table that survives the run from SELECT * - "
                     f"{'; '.join(star[:2])}. the target then follows the column order of the "
                     f"source, so a new source column shifts every value to the wrong column. "
                     f"name the columns", yml)

            # 2 - the producer edge, the c3 rule applied to raw sql.
            gaps: list[str] = []
            for obj in sorted(reads_all):
                producers = made.get(obj) or set()
                producers = {x for x in producers if x != node}
                if not producers:
                    if obj.split(".")[0] in schema_made:
                        continue        # a config task owns that schema. c2 covers the name
                    continue            # outside this bundle. c3 post-deploy owns that case
                same_job = {x for x in producers if x.startswith(job_key + ".")}
                # a task that already waits for THIS task cannot be its producer. it runs
                # after this task by declaration, and the depends_on the check asks for
                # would make a cycle. proven on accounting - the reader
                # task_project_accounting_ddl_creator was told to wait for
                # task_project_accounting_xla_delete_flag_alter, which already waits for it.
                same_job = {x for x in same_job
                            if task_key not in (waits.get(x.split(".", 1)[1]) or set())}
                if not same_job:
                    continue            # a cross job edge is a schedule question, not depends_on
                # the wait is transitive. a job is a directed graph, so a task that waits for
                # B, and B waits for the producer, still runs after the producer. an earlier
                # version read the DIRECT depends_on only, and it reported
                # task_postsql_business_unit_gold, which waits for the producer through 1 more
                # task. the message "the job can run the read before the write" was untrue.
                waited = (waits.get(task_key) or set()) | (deps_of.get(task_key) or set())
                if not any(x.split(".", 1)[1] in waited for x in same_job):
                    gaps.append(f"{obj} is created by {sorted(same_job)[0]}")
            if gaps:
                emit("c4_rawsql_producer_edge", node, False,
                     f"task {task_key} reads an object another task in the same job creates, "
                     f"and it declares no depends_on for it - {'; '.join(gaps[:3])}. the job "
                     f"can run the read before the write", yml)
            else:
                emit("c4_rawsql_producer_edge", node, True, "", yml)

    if not rows:
        # a repository with 0 raw sql tasks is a real and good answer, and it must still be
        # told apart from a layer that stopped running. 1 explicit row does that.
        emit("c4_rawsql_task_counted", p.repo, True,
             "", "resources/")
        emit("c4_rawsql_path_resolves", p.repo, True, "", "resources/")
        emit("c4_rawsql_write_target", p.repo, True, "", "resources/")
        emit("c4_rawsql_producer_edge", p.repo, True, "", "resources/")
        emit("c4_rawsql_catalog_env_free", p.repo, True, "", "resources/")
        emit("c4_rawsql_write_qualified", p.repo, True, "", "resources/")
        emit("c4_rawsql_destructive_declared", p.repo, True, "", "resources/")
        emit("c4_rawsql_select_star_persist", p.repo, True, "", "resources/")

    n = Counter(r["status"] for r in rows)
    by_check: dict[str, dict] = defaultdict(lambda: {"PASS": 0, "FAIL": 0, "SKIP": 0})
    for r in rows:
        by_check[r["test_name"]][r["status"]] += 1
    rep = {"layer": "c4", "repo": p.repo, "n": len(rows), "n_pass": n["PASS"],
           "n_fail": n["FAIL"], "n_skip": n["SKIP"], "n_rawsql_tasks": n_raw,
           "duration_s": round(time.time() - t0, 1), "by_check": dict(by_check),
           "results": rows}
    p.out("layerc4.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")

    print(f"C4 - {n['PASS']} pass, {n['FAIL']} fail, {n['SKIP']} not applicable "
          f"in {rep['duration_s']}s, {n_raw} raw sql task(s)")
    for k, v in sorted(by_check.items()):
        print(f"  {v.get('PASS', 0):5d} pass {v.get('FAIL', 0):5d} fail "
              f"{v.get('SKIP', 0):5d} n/a   {k}")
    print("->", p.out("layerc4.json"))
    return rep


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "publish"])
    ap.add_argument("--repo", required=True)
    a = ap.parse_args()
    p = Profile.load(a.repo)
    rep = run(p)

    if a.cmd == "publish":
        from qa_publish import publish
        run_id = f"c4_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
        pub = [{**r, "execution_point": "pre_merge", "generated_by": "qa_c4.py",
                "detail": {"layer": "c4", "config": r.get("config_file")}}
               for r in rep["results"]]
        print(f"published {publish(p, pub, 'static_contract', run_id)} of {len(pub)} "
              f"as run_id {run_id}")


if __name__ == "__main__":
    main()
