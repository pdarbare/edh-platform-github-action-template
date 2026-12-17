"""C5 - the environment parity gate. 5 rules, pre-merge, no workspace.

verdict - this module is the first check in the estate that reads more than 1 deploy target.
every other config check runs 1 target at a time. `validate-dab.sh` is 1 line,
`databricks bundle validate -t $ENVIRONMENT`. `qa_config_gate.py` runs the 1 target the
declaration names. so nothing compares dev, tst, stg and prd to each other, and the 4
environments drifted on 161 points in 100 repositories. the audit is
`nonprod-refresh/W-H_CONFIG_AS_CODE_PARITY.md`.

this module loads all 4 targets of 1 bundle and fails on a difference that must not exist.
it reads the working copy only. it makes no Databricks call and it needs no credential.

  c5_r1_target_key_set        the resource key set is the same in the 4 targets
  c5_r2_tag_parity            a tag key on a job in 1 target is on that job in every target
  c5_r3_permission_parity     the principal set on a target is the same in the 4 targets
  c5_r4_source_var_isolation  a *_source variable in a non production target does not hold
                              the production value
  c5_r5_schedule_declared     a job schedule resolves a pause status in every target
  c5_r6_include_covers_resources  an include glob in databricks.yml reaches every resource
                              file, so no resource file is dead
  c5_waiver_valid             a waiver carries a reason, an owner and a date

the binding rule, copied from qa_c2.py - a rule that cannot resolve its input FAILS. it never
passes. a bundle whose yaml does not parse is a FAIL and not a skip.

how a service principal is compared. the bundle writes a permission principal as a uuid, and
the name sits in a trailing comment on the same line. a raw uuid compare would flag every
repository, because each environment has its own service principal. so this module builds a
uuid to name map out of those comments and then removes the environment suffix, and
`sp_dbxwf_iplegal_dev` joins `sp_dbxwf_iplegal_prd`. the suffix list is measured, not
invented - a scan of the 74 bundles that declare all 4 targets found 592 permission service
principals, 588 of which carry the name in the comment, and 6 name families of which 5 carry
exactly the suffixes dev, tst, stg and prd. the scan is
`nonprod-refresh/wi_probe.py`. a uuid with no comment is compared as the uuid and the row says
so, because inventing a name for it would be a guess.

the waiver. a deliberate difference is declared in `tests/qa/qa_parity_waivers.yml` in the
repository under test. a waiver must carry a reason, an owner and an expiry date. a waiver
with no owner or no date is itself a FAIL, so a waiver cannot be a silent hole. a waiver past
its date stops suppressing and the gate prints it, because a waiver that never expires is not
a waiver.

    python qa_c5.py run --repo edh-enterprise-ingestion-deng
    python qa_c5.py run --repo x --rules c5_r1_target_key_set,c5_r2_tag_parity

owner - harsh kumar. added 2026-08-08.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from qa_repo import Profile  # noqa: E402

# the 4 deploy targets this module compares. local and sbx are excluded on purpose. local is a
# per developer copy and sbx is a prototype workspace, so neither is part of the promotion
# path and neither has to match the other 3.
CORE = ("dev", "tst", "stg", "prd")
PROD = "prd"

WAIVERS = "tests/qa/qa_parity_waivers.yml"

RULES = ("c5_r1_target_key_set", "c5_r2_tag_parity", "c5_r3_permission_parity",
         "c5_r4_source_var_isolation", "c5_r5_schedule_declared",
         "c5_r6_include_covers_resources")

# the resource kinds a target may declare. a bundle in this estate declares jobs and
# pipelines only, measured over the 1342 resource files of qcom-it-627.
KINDS = ("jobs", "pipelines")

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_SP_LINE = re.compile(r"service_principal_name:\s*([^\s#]+)\s*(?:#\s*(.*))?$")
# measured on the estate, see the module docstring. sbx and local are in the list because the
# name map is built from every line of the file and a sbx name must normalise too.
_ENV_SUFFIX = re.compile(r"_(dev|tst|stg|prd|sbx|local)$", re.I)

# the production source tokens rule 4 looks for are not a list. the rule compares a non
# production value against the value the prd target itself declares, so a new production
# schema name needs no change here.


def _merge(a: dict, b: dict) -> dict:
    """deep merge b onto a and return a new dict. b wins on a leaf."""
    out = dict(a)
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class Bundle:
    """1 Databricks Asset Bundle (a yaml file set that declares jobs per environment).

    the bundle is not 1 file. `databricks.yml` holds the targets and an `include` list of
    globs, and each included file may add a base resource or a per target overlay. a check
    that reads `databricks.yml` alone sees no job at all in this estate, because every job
    lives under `resources/`. so this class expands the include list the way the databricks
    cli does, and it keeps the base layer and the per target overlay apart.
    """

    def __init__(self, root: Path):
        import yaml
        self.root = Path(root)
        self.errors: list[str] = []
        self.files: list[Path] = []
        self.sp_names: dict[str, str] = {}
        self.base: dict = {}          # kind -> key -> body, shared by every target
        self.overlay: dict = {}       # target -> kind -> key -> body
        self.targets: dict = {}       # target -> the target block of databricks.yml
        self.top_variables: dict = {}  # the top level variables block of databricks.yml

        f = self.root / "databricks.yml"
        if not f.exists():
            self.errors.append(f"no databricks.yml in {self.root}")
            return
        docs = []
        for path in [f] + self._included(f, yaml):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                self.errors.append(f"{path.name} cannot be read - {e}")
                continue
            self.sp_names.update(self._names(text))
            try:
                y = yaml.safe_load(text) or {}
            except Exception as e:
                self.errors.append(f"{path.relative_to(self.root)} does not parse - "
                                   f"{type(e).__name__}")
                continue
            if not isinstance(y, dict):
                continue
            self.files.append(path)
            docs.append(y)

        # the top level variables block lives in databricks.yml, which is docs[0].
        if docs and isinstance(docs[0].get("variables"), dict):
            self.top_variables = docs[0]["variables"]

        for y, path in zip(docs, list(self.files)):
            for kind, body in ((y.get("resources") or {})).items():
                if not isinstance(body, dict):
                    continue
                if kind not in KINDS and any(not isinstance(v, dict) for v in body.values()):
                    # the file writes `resources: <jobkey>:` and leaves out the `jobs:` level,
                    # so the key sits where the kind belongs. the databricks cli rejects it.
                    # measured once in the org, resources/silver/webanalytics.yml of
                    # edh-enterprise-marketing-deng. it is reported, never skipped.
                    self.errors.append(
                        f"{path.relative_to(self.root).as_posix()} declares 'resources: "
                        f"{kind}:' with no resource kind above it. the kinds are "
                        f"{list(KINDS)}")
                    continue
                self.base.setdefault(kind, {})
                for key, val in body.items():
                    if not isinstance(val, dict):
                        self.errors.append(
                            f"{path.relative_to(self.root).as_posix()} declares "
                            f"{kind}.{key} as a {type(val).__name__} and not a mapping")
                        continue
                    self.base[kind][key] = _merge(self.base[kind].get(key) or {}, val)
            for tname, tbody in ((y.get("targets") or {})).items():
                if not isinstance(tbody, dict):
                    continue
                self.targets[tname] = _merge(self.targets.get(tname) or {},
                                             {k: v for k, v in tbody.items()
                                              if k != "resources"})
                for kind, body in ((tbody.get("resources") or {})).items():
                    if not isinstance(body, dict):
                        continue
                    o = self.overlay.setdefault(tname, {}).setdefault(kind, {})
                    for key, val in body.items():
                        if val is not None and not isinstance(val, dict):
                            self.errors.append(
                                f"{path.relative_to(self.root).as_posix()} declares "
                                f"targets.{tname}.resources.{kind}.{key} as a "
                                f"{type(val).__name__} and not a mapping")
                            continue
                        o[key] = _merge(o.get(key) or {}, val or {})

    def _included(self, root_file: Path, yaml) -> list[Path]:
        try:
            y = yaml.safe_load(root_file.read_text(encoding="utf-8", errors="replace")) or {}
        except Exception:
            return []
        out: list[Path] = []
        for pat in (y.get("include") or []):
            if not isinstance(pat, str):
                continue
            out += sorted(p for p in self.root.glob(pat) if p.is_file())
        return out

    def uncovered_resource_files(self) -> tuple[list[str], list[str]]:
        """the resource files that no include glob reaches, and the globs that were read.

        the Databricks command line tool reads databricks.yml, then every file the include
        globs match. a yaml file that declares resources or targets and that no glob matches
        is dead. the tool never opens it, so every job, tag and permission inside it is absent
        from all 4 targets, and the file still sits in the repository where a reader believes
        it is live.

        measured 2026-08-08 on edh-enterprise-federated-deng. the include list is the single
        glob resources/*/*.yml, so resources/tags.yml and resources/notification.yml are never
        read. 42 tag values are dead and 21 jobs lose the JobOwner tag. the audit is
        nonprod-refresh/W-I_PARITY_GATE_BUILD.md.

        a file is a candidate only when it parses and its top level holds resources or
        targets. that keeps a workflow file, a test fixture and a lint configuration out of
        the answer, because none of them declares a bundle resource.
        """
        import yaml
        root_file = self.root / "databricks.yml"
        if not root_file.exists():
            return [], []
        try:
            y = yaml.safe_load(root_file.read_text(encoding="utf-8", errors="replace")) or {}
        except Exception:
            return [], []
        globs = [g for g in (y.get("include") or []) if isinstance(g, str)]
        covered = set()
        for pat in globs:
            covered.update(p.resolve() for p in self.root.glob(pat) if p.is_file())

        skip_dir = {".git", ".github", "venv", ".venv", "node_modules", "tmp_exec",
                    "__pycache__", "target", "build"}
        out = []
        for path in sorted(list(self.root.rglob("*.yml")) + list(self.root.rglob("*.yaml"))):
            if not path.is_file() or path.resolve() == root_file.resolve():
                continue
            if skip_dir & set(path.relative_to(self.root).parts):
                continue
            if path.resolve() in covered:
                continue
            try:
                doc = yaml.safe_load(path.read_text(encoding="utf-8", errors="replace")) or {}
            except Exception:
                continue
            if not isinstance(doc, dict):
                continue
            if isinstance(doc.get("resources"), dict) or isinstance(doc.get("targets"), dict):
                out.append(path.relative_to(self.root).as_posix())
        return out, globs

    @staticmethod
    def _names(text: str) -> dict:
        """uuid -> the service principal name the file writes in the trailing comment."""
        out = {}
        for line in text.splitlines():
            m = _SP_LINE.search(line)
            if not m:
                continue
            val = m.group(1).strip().strip('"\'')
            cmt = (m.group(2) or "").strip().strip('"\'').strip()
            if _UUID.match(val) and cmt:
                out[val.lower()] = cmt.split()[0]
        return out

    # ------------------------------------------------------------------ per target views
    @property
    def core(self) -> list[str]:
        return [t for t in CORE if t in self.targets]

    def keys(self, target: str, kind: str) -> set:
        base = set((self.base.get(kind) or {}).keys())
        over = set((((self.overlay.get(target) or {}).get(kind)) or {}).keys())
        return base | over

    def resource(self, target: str, kind: str, key: str) -> dict:
        b = (self.base.get(kind) or {}).get(key) or {}
        o = (((self.overlay.get(target) or {}).get(kind)) or {}).get(key) or {}
        return _merge(b, o)

    def preset_tags(self, target: str) -> dict:
        return (((self.targets.get(target) or {}).get("presets")) or {}).get("tags") or {}

    def variables(self, target: str) -> dict:
        """the resolved variable map of 1 target, target value over the top level default.

        precedence copies qa_repo.Profile.variables, which copies the databricks cli. a
        variable with no default and no target value stays absent and is reported, never
        guessed.
        """
        out = {}
        for k, v in (self.top_variables or {}).items():
            if isinstance(v, dict):
                if v.get("default") is not None:
                    out[k] = str(v["default"])
            elif v is not None:
                out[k] = str(v)
        for k, v in (((self.targets.get(target) or {}).get("variables")) or {}).items():
            if v is not None:
                out[k] = str(v)
        return out

    def permissions(self, target: str) -> list[dict]:
        """the permission list that applies to every resource of 1 target.

        a per job permission list is merged in as well. only 3 resource files in the org
        declare one, measured with a grep over `*/resources/`, but a rule that ignored them
        would report a set that the deploy does not use.
        """
        out = [p for p in (((self.targets.get(target) or {}).get("permissions")) or [])
               if isinstance(p, dict)]
        for kind in KINDS:
            for key in sorted(self.keys(target, kind)):
                for p in (self.resource(target, kind, key).get("permissions") or []):
                    if isinstance(p, dict):
                        out.append(p)
        return out

    def principal(self, p: dict) -> str:
        """1 permission entry as a comparable label, with the environment suffix removed."""
        if p.get("group_name") is not None:
            return "group:" + _ENV_SUFFIX.sub("", str(p["group_name"]).strip())
        if p.get("user_name") is not None:
            return "user:" + str(p["user_name"]).strip()
        sp = p.get("service_principal_name")
        if sp is None:
            return "unknown:" + json.dumps(p, sort_keys=True)
        s = str(sp).strip().strip('"\'')
        name = self.sp_names.get(s.lower())
        if name:
            return "sp:" + _ENV_SUFFIX.sub("", name)
        if _UUID.match(s):
            # no comment names this uuid, so it is compared as the uuid. the row says so.
            return "sp-uuid:" + s.lower()
        return "sp:" + _ENV_SUFFIX.sub("", s)


# ---------------------------------------------------------------------------- waivers
def load_waivers(root: Path) -> tuple[list[dict], list[str], list[str]]:
    """read the per repository waiver file.

    returns the usable waivers, the rejects (a waiver with no owner, reason or date) and the
    expired ones. an expired waiver is not usable, so the finding it covered comes back.
    """
    f = Path(root) / WAIVERS
    if not f.exists():
        return [], [], []
    import yaml
    try:
        y = yaml.safe_load(f.read_text(encoding="utf-8", errors="replace")) or {}
    except Exception as e:
        return [], [f"{WAIVERS} does not parse - {type(e).__name__}"], []
    good, bad, old = [], [], []
    today = dt.date.today()
    for i, w in enumerate(y.get("waivers") or []):
        label = f"waiver {i + 1}"
        if not isinstance(w, dict):
            bad.append(f"{label} is not a mapping")
            continue
        label = f"waiver {i + 1} ({w.get('rule', 'no rule')} / {w.get('key', 'no key')})"
        miss = [k for k in ("rule", "key", "reason", "owner", "expires") if not w.get(k)]
        if miss:
            bad.append(f"{label} has no {', '.join(miss)}")
            continue
        try:
            exp = dt.date.fromisoformat(str(w["expires"]))
        except ValueError:
            bad.append(f"{label} has expires '{w['expires']}', which is not a date "
                       f"in the form YYYY-MM-DD")
            continue
        if exp < today:
            old.append(f"{label} expired on {exp}, owner {w['owner']}. it no longer "
                       f"suppresses anything")
            continue
        good.append(dict(w, expires=str(exp)))
    return good, bad, old


def waived(waivers: list[dict], rule: str, key: str, detail: str | None) -> dict | None:
    for w in waivers:
        if str(w["rule"]) != rule:
            continue
        if not fnmatch.fnmatch(str(key), str(w["key"])):
            continue
        d = w.get("detail")
        if d and not fnmatch.fnmatch(str(detail or ""), str(d)):
            continue
        return w
    return None


# ---------------------------------------------------------------------------- the audit
def audit(p: Profile, rules: tuple[str, ...] = RULES) -> list[dict]:
    b = Bundle(p.path)
    waivers, bad_waivers, expired = load_waivers(p.path)
    rows: list[dict] = []
    rel = "databricks.yml"

    def emit(name, key, ok, msg, cfg=rel, sev="BLOCK", skip=False, detail=None):
        if not ok and not skip:
            w = waived(waivers, name, key, detail)
            if w:
                rows.append({"test_name": name, "dataset": f"{p.repo}/{key}", "status": "SKIP",
                             "severity": sev, "config_file": cfg,
                             "message": f"waived until {w['expires']} by {w['owner']} - "
                                        f"{w['reason']}. the finding was - {msg}"})
                return
        rows.append({"test_name": name, "dataset": f"{p.repo}/{key}",
                     "status": "SKIP" if skip else ("PASS" if ok else "FAIL"),
                     "severity": sev, "message": "" if ok and not skip else msg,
                     "config_file": cfg})

    # a waiver defect is judged first, because a run judged with a broken waiver file says
    # nothing about the repository.
    for why in bad_waivers:
        rows.append({"test_name": "c5_waiver_valid", "dataset": f"{p.repo}/{why.split()[1]}",
                     "status": "FAIL", "severity": "BLOCK", "config_file": WAIVERS,
                     "message": f"{WAIVERS} - {why}. a waiver must carry a rule, a key, a "
                                f"reason, an owner and an expires date in the form "
                                f"YYYY-MM-DD"})
    for why in expired:
        rows.append({"test_name": "c5_waiver_valid", "dataset": f"{p.repo}/expired",
                     "status": "FAIL", "severity": "WARN", "config_file": WAIVERS,
                     "message": f"{WAIVERS} - {why}. renew it with a new date and a reason, "
                                f"or fix the difference it covered"})
    if not bad_waivers and not expired:
        rows.append({"test_name": "c5_waiver_valid", "dataset": p.repo, "status": "PASS",
                     "severity": "BLOCK", "message": "", "config_file": WAIVERS})

    if b.errors:
        for e in b.errors:
            rows.append({"test_name": "c5_r1_target_key_set", "dataset": p.repo,
                         "status": "FAIL", "severity": "BLOCK", "config_file": rel,
                         "message": f"the parity gate cannot resolve its input - {e}. a "
                                    f"bundle that does not load is a failure and not a skip"})
        return rows

    # ------------------------------------------------- rule 6, the include globs cover the tree
    # why - a resource file that no include glob reaches is never opened by the Databricks
    # command line tool. every job, tag and permission in it is absent from all 4 targets at
    # once, so no rule that compares targets can ever see the loss. rule 6 runs before the
    # target count check, because a bundle with 1 target can hold a dead file too.
    if "c5_r6_include_covers_resources" in rules:
        dead, globs = b.uncovered_resource_files()
        if not globs:
            rows.append({"test_name": "c5_r6_include_covers_resources", "dataset": p.repo,
                         "status": "FAIL", "severity": "BLOCK", "config_file": rel,
                         "message": "databricks.yml declares no include list. every resource "
                                    "file in this repository is dead, because the Databricks "
                                    "command line tool opens only databricks.yml and the "
                                    "files the include globs match"})
        elif dead:
            for f in dead:
                emit("c5_r6_include_covers_resources", f, False,
                     f"{f} declares bundle resources and no include glob in databricks.yml "
                     f"reaches it. the globs are {globs}. the Databricks command line tool "
                     f"never opens this file, so everything it declares is absent from every "
                     f"target. add a glob that matches it, or delete the file", cfg=f,
                     detail=f)
        else:
            rows.append({"test_name": "c5_r6_include_covers_resources", "dataset": p.repo,
                         "status": "PASS", "severity": "BLOCK", "config_file": rel,
                         "message": ""})

    ts = b.core
    if len(ts) < 2:
        rows.append({"test_name": "c5_r1_target_key_set", "dataset": p.repo, "status": "SKIP",
                     "severity": "BLOCK", "config_file": rel,
                     "message": f"the bundle declares {sorted(b.targets) or 'no target'}. "
                                f"parity needs 2 or more of {list(CORE)}"})
        return rows

    # ------------------------------------------------------------------ rule 1, key set
    # why - a job that exists in prd alone cannot be exercised anywhere before production.
    if "c5_r1_target_key_set" in rules:
        # a bundle that declares no job and no pipeline gives this rule nothing to compare. it
        # must still leave a row, because a rule that prints nothing cannot be told apart from
        # a rule that was removed, and the arm inventory of the gate reads these rows.
        if not any(b.keys(t, kind) for t in ts for kind in KINDS):
            rows.append({"test_name": "c5_r1_target_key_set", "dataset": p.repo,
                         "status": "SKIP", "severity": "BLOCK", "config_file": rel,
                         "message": f"{rel} declares no job and no pipeline in any of "
                                    f"{sorted(ts)}, so there is no key to compare"})
        for kind in KINDS:
            per = {t: b.keys(t, kind) for t in ts}
            allk = set().union(*per.values())
            for key in sorted(allk):
                have = [t for t in ts if key in per[t]]
                miss = [t for t in ts if key not in per[t]]
                emit("c5_r1_target_key_set", key, not miss,
                     f"{rel} declares the {kind[:-1]} '{key}' in target {have[0] if have else '-'} and not in "
                     f"target {miss[0] if miss else '-'}. present in {have}, absent in {miss}. a resource that "
                     f"exists in 1 environment only cannot be tested in another")

    # ------------------------------------------------------------------ rule 2, tags
    # why - all 43 resources/tags.yml files declare the prd target and no other, so 448 jobs
    # carry JobOwner and CriticalStatus in prd alone. a tag error surfaces in production.
    if "c5_r2_tag_parity" in rules:
        # the same reason as rule 1. no job and no pipeline means no tag to compare, and the
        # row says so rather than the rule going quiet.
        if not any(b.keys(t, kind) for t in ts for kind in KINDS):
            rows.append({"test_name": "c5_r2_tag_parity", "dataset": p.repo,
                         "status": "SKIP", "severity": "BLOCK",
                         "config_file": "resources/tags.yml",
                         "message": f"{rel} declares no job and no pipeline in any of "
                                    f"{sorted(ts)}, so there is no tag to compare"})
        for kind in KINDS:
            shared = set.intersection(*[b.keys(t, kind) for t in ts]) if ts else set()
            for key in sorted(shared):
                per = {}
                for t in ts:
                    tags = dict(b.preset_tags(t))
                    tags.update(b.resource(t, kind, key).get("tags") or {})
                    per[t] = set(tags)
                allt = set().union(*per.values()) if per else set()
                for tag in sorted(allt):
                    have = [t for t in ts if tag in per[t]]
                    miss = [t for t in ts if tag not in per[t]]
                    src = f"resources/tags.yml or {rel}"
                    emit("c5_r2_tag_parity", key, not miss,
                         f"{src} gives the {kind[:-1]} '{key}' the tag key '{tag}' in target "
                         f"{have[0] if have else '-'} and not in target {miss[0] if miss else '-'}. present in {have}, absent "
                         f"in {miss}. a tag that exists in 1 environment cannot be proved "
                         f"before that environment", cfg="resources/tags.yml", detail=tag)

    # ------------------------------------------------------------------ rule 3, permissions
    # why - sp_lambda_dbx and sp_controlm_dbx are granted on 1 side in 8 repositories, so an
    # external trigger that works in prd fails in the lower environment at run time.
    if "c5_r3_permission_parity" in rules:
        per = {t: {b.principal(x) for x in b.permissions(t)} for t in ts}
        allp = set().union(*per.values()) if per else set()
        for pr in sorted(allp):
            have = [t for t in ts if pr in per[t]]
            miss = [t for t in ts if pr not in per[t]]
            note = ("" if not pr.startswith("sp-uuid:") else
                    " this service principal has no name comment on its line, so it is "
                    "compared as the uuid. add the name as a trailing comment")
            emit("c5_r3_permission_parity", pr, not miss,
                 f"{rel} grants '{pr}' in target {have[0] if have else '-'} and not in target {miss[0] if miss else '-'}. "
                 f"present in {have}, absent in {miss}. the environment suffix is removed "
                 f"before the compare.{note}")

    # ------------------------------------------------------------------ rule 4, sources
    # why - dtqct_source and its siblings hold the same production schema in tst, stg and prd
    # in 10 repositories, so tst gives no early warning of an upstream schema change.
    if "c5_r4_source_var_isolation" in rules:
        if PROD not in ts:
            rows.append({"test_name": "c5_r4_source_var_isolation", "dataset": p.repo,
                         "status": "SKIP", "severity": "BLOCK", "config_file": rel,
                         "message": f"the bundle declares no {PROD} target, so there is no "
                                    f"production value to isolate against"})
        else:
            pv = b.variables(PROD)
            names = sorted(v for v in pv if v.endswith("_source"))
            if not names:
                rows.append({"test_name": "c5_r4_source_var_isolation", "dataset": p.repo,
                             "status": "SKIP", "severity": "BLOCK", "config_file": rel,
                             "message": "the bundle declares no variable whose name ends "
                                        "_source"})
            for v in names:
                for t in ts:
                    if t == PROD:
                        continue
                    tv = b.variables(t).get(v)
                    same = tv is not None and str(tv) == str(pv[v])
                    emit("c5_r4_source_var_isolation", v, not same,
                         f"{rel} sets the variable '{v}' to '{tv}' in target {t} and to the "
                         f"same value in target {PROD}. targets {t} and {PROD} therefore read "
                         f"1 source, so {t} gives no early warning of a change in it",
                         detail=t)

    # ------------------------------------------------------------------ rule 5, schedules
    # why - scheduled_status is UNPAUSED in prd and PAUSED in dev and tst in 52 repositories,
    # and it is PAUSED in all 4 in 19 more. a target that declares no value at all deploys a
    # literal ${var.scheduled_status} and the job never runs.
    if "c5_r5_schedule_declared" in rules:
        seen = 0
        for kind in KINDS:
            for key in sorted(set().union(*[b.keys(t, kind) for t in ts])):
                res = {t: b.resource(t, kind, key) for t in ts if key in b.keys(t, kind)}
                sched = {t: ((r.get("schedule") or {}).get("pause_status"))
                         for t, r in res.items()}
                if not any(v is not None for v in sched.values()):
                    continue
                seen += 1
                has = [t for t, v in sched.items() if v is not None]
                miss = [t for t in res if sched.get(t) is None]
                emit("c5_r5_schedule_declared", key, not miss,
                     f"{rel} and resources/ give the {kind[:-1]} '{key}' a schedule pause "
                     f"status in target {has[0] if has else '-'} and none in target "
                     f"{miss[0] if miss else '-'}. present in {has}, absent in {miss}")
                # a declared value must also resolve. an unresolved ${var.x} means the target
                # does not set the variable, and the deploy writes the literal text.
                res_v = {}
                for t in has:
                    val = str(sched[t])
                    if "${" in val:
                        vmap = b.variables(t)
                        val = re.sub(r"\$\{var\.([a-zA-Z0-9_]+)\}",
                                     lambda m: vmap.get(m.group(1), m.group(0)), val)
                    res_v[t] = val
                    emit("c5_r5_schedule_declared", key, "${" not in val,
                         f"{rel} target {t} does not set the variable in the pause status "
                         f"'{sched[t]}' of the {kind[:-1]} '{key}', so it stays unresolved as "
                         f"'{val}'. declare the variable in target {t}", detail=t)
                if PROD in res_v:
                    for t in has:
                        if t == PROD or res_v[t] == res_v[PROD]:
                            continue
                        emit("c5_r5_schedule_declared", key, False,
                             f"{rel} gives the {kind[:-1]} '{key}' the pause status "
                             f"'{res_v[t]}' in target {t} and '{res_v[PROD]}' in target "
                             f"{PROD}. whether a non production schedule runs is a policy "
                             f"choice, so this is a warning and it does not block",
                             sev="WARN", detail=t)
        if not seen:
            rows.append({"test_name": "c5_r5_schedule_declared", "dataset": p.repo,
                         "status": "SKIP", "severity": "BLOCK", "config_file": rel,
                         "message": "no job or pipeline in the bundle declares a schedule"})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="run", choices=["run"])
    ap.add_argument("--repo", default="edh-enterprise-ingestion-deng")
    ap.add_argument("--rules", default=",".join(RULES),
                    help="the rules to run, comma separated. every rule is switchable")
    # the layer contract with qa_config_gate.py is "write the result file and exit 0", and the
    # gate judges the rows against the ratchet. this flag is for a person who runs 1 layer by
    # hand and wants a shell exit code, and for the red and green proof.
    ap.add_argument("--exit-on-fail", action="store_true",
                    help="exit 1 when a BLOCK rule fails, instead of the layer default 0")
    a = ap.parse_args()
    p = Profile.load(a.repo)
    rules = tuple(r.strip() for r in a.rules.split(",") if r.strip())
    unknown = [r for r in rules if r not in RULES]
    if unknown:
        print(f"unknown rule name {unknown}. the rules are {list(RULES)}")
        sys.exit(2)

    t0 = time.time()
    rows = audit(p, rules)
    n = Counter(r["status"] for r in rows)
    by_check = defaultdict(Counter)
    for r in rows:
        by_check[r["test_name"]][r["status"]] += 1

    rep = {"repo": p.repo, "layer": "c5", "n": len(rows),
           "n_pass": n["PASS"], "n_fail": n["FAIL"], "n_skip": n["SKIP"],
           "duration_s": round(time.time() - t0, 1),
           "rules": list(rules),
           "by_check": {k: dict(v) for k, v in sorted(by_check.items())},
           "results": rows}
    p.out("layerc5.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")

    print(f"C5 - {n['PASS']} pass, {n['FAIL']} fail, {n['SKIP']} not applicable "
          f"in {rep['duration_s']}s")
    for k, v in sorted(by_check.items()):
        print(f"  {v.get('PASS', 0):5d} pass {v.get('FAIL', 0):5d} fail "
              f"{v.get('SKIP', 0):5d} n/a   {k}")
    print("->", p.out("layerc5.json"))

    block = [r for r in rows if r["status"] == "FAIL" and r["severity"] == "BLOCK"]
    warn = [r for r in rows if r["status"] == "FAIL" and r["severity"] == "WARN"]
    for r in warn[:20]:
        print(f"WARN  {r['test_name']}  {r['message']}")
    for r in block[:40]:
        print(f"FAIL  {r['test_name']}  {r['message']}")
    if len(block) > 40:
        print(f"... and {len(block) - 40} more blocking rows in the result file")
    if a.exit_on_fail:
        if not rows:
            print("the parity gate asserted nothing. that is a broken gate, not a clean "
                  "repository")
            sys.exit(2)
        sys.exit(1 if block else 0)


if __name__ == "__main__":
    main()
