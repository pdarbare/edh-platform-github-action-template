"""repo profile - the one place a repository specific fact lives.

every other module in the harness reads a Profile instead of a hard-coded constant, so the
same suite runs against any EDH deng repository by naming a different profile.

a profile is a small json file in profiles/. the only required key is repo. everything else
is derived from the working copy - the bundle name and the per-target variable map come out
of databricks.yml, not out of the profile, so a repo cannot drift from its own declaration.

    from qa_repo import Profile
    p = Profile.load("edh-enterprise-accounting-deng")
    p.catalog          # enterprise_dev
    p.bundle           # edh_enterprise_accounting_deng   (read from databricks.yml)
    p.resolve("enterprise_external_${var.cdqct_source}.qctdm.x")
                       # enterprise_external_dev_cdqctsup.qctdm.x

read only. no databricks call, no network.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

HERE = Path(__file__).parent
PROFILES = HERE / "profiles"
OUT = HERE.parent / "out"

_VAR = re.compile(r"\$\{([a-zA-Z0-9_.]+)\}")

# where the org clones live. a profile may override with "local_path", and the environment
# variable QA_ALL_REPOS overrides the default. the default is the workstation layout, so
# nothing local changes, and a build agent that has no such folder sets the variable or
# writes local_path instead of carrying a personal path into a shared repository.
_DEFAULT_ALL_REPOS = HERE.resolve().parents[2] / "all-repos"
ALL_REPOS = Path(os.environ.get("QA_ALL_REPOS", str(_DEFAULT_ALL_REPOS)))

DEFAULTS = {
    "org": "qcom-it-627",
    "target": "dev",
    "catalog": "enterprise_dev",
    "ingest_catalog": "enterprise_ingest_dev",
    "store_catalog": "enterprise_dev",
    "store_schema": "utility_data_quality",
    "warehouse_id": "b5222bac30e9ec2c",
    "workspace": "https://qualcomm-edh-enterprise-ws-dev.cloud.databricks.com",
    "workspace_id": "3983829797699651",
    # substituted for ${workspace.current_user.userName}. a profile or the environment sets
    # it. no person is named in a shared default.
    "email": os.environ.get("QA_OWNER_EMAIL", ""),
    "sentinel": "9000-12-31",
    "shards": 3,
    "cron": "0 23 4 * * ?",
    "timezone": "Asia/Kolkata",
    "shrink_tol_pct": 10.0,
    "source_parity_tol_pct": 25.0,
    "freshness_slack_days": 7,
}


class Profile:
    """one repository under test."""

    def __init__(self, d: dict):
        self.d = dict(DEFAULTS)
        self.d.update(d)
        # the keys the caller wrote, so a hand written profile always beats a derived value
        self._explicit = set(d)
        self.repo: str = self.d["repo"]
        self._dab: dict | None = None

    # ---------------------------------------------------------------- loading
    @classmethod
    def load(cls, repo: str) -> "Profile":
        """load profiles/<repo>.json, or synthesise a default profile if none is written."""
        f = PROFILES / f"{repo}.json"
        if f.exists():
            return cls(json.loads(f.read_text(encoding="utf-8")))
        return cls({"repo": repo})

    @classmethod
    def list_profiles(cls) -> list[str]:
        return sorted(p.stem for p in PROFILES.glob("*.json")) if PROFILES.exists() else []

    def __getattr__(self, k):
        try:
            return self.__dict__["d"][k]
        except KeyError:
            raise AttributeError(k)

    # ---------------------------------------------------------------- catalogs
    @property
    def env(self) -> str:
        """the env token of the deploy target, from the target's own env variable.

        the DAB passes the sql runner a job parameter named env, set to ${var.env}, so this
        is what a config template and a sql template resolve to. it is NOT the target name.
        on sbx and local the target name is sbx or local while var.env stays dev.
        """
        if "env" in self._explicit:
            return str(self.d["env"])
        try:
            v = (self.variables(self.d["target"]) or {}).get("env")
        except Exception:
            v = None
        return str(v or self.d["target"])

    def _cat(self, key: str) -> str:
        """a catalog name that follows the deploy target, unless the profile pins one.

        the default names all end in the env token, so the token is swapped rather than a
        new name invented. an earlier version pinned enterprise_dev for every target, so on
        tst the bundle named enterprise_tst and the harness named enterprise_dev, and the 2
        never joined. proven 2026-08-07, see 48_target_matrix.
        """
        if key in self._explicit:
            return str(self.d[key])
        base = str(DEFAULTS[key])
        return base[: -len("dev")] + self.env if base.endswith("dev") else base

    @property
    def catalog(self) -> str:
        return self._cat("catalog")

    @property
    def ingest_catalog(self) -> str:
        return self._cat("ingest_catalog")

    @property
    def store_catalog(self) -> str:
        return self._cat("store_catalog")

    # ---------------------------------------------------------------- paths
    @property
    def path(self) -> Path:
        p = self.d.get("local_path")
        return Path(p) if p else ALL_REPOS / self.d["org"] / self.repo

    def out(self, suffix: str) -> Path:
        """per-repo artifact path, so two repos never overwrite each other."""
        OUT.mkdir(parents=True, exist_ok=True)
        return OUT / f"{self.repo}.{suffix}"

    # ---------------------------------------------------------------- databricks.yml
    @property
    def dab(self) -> dict:
        """parsed databricks.yml. empty dict when the working copy is absent."""
        if self._dab is None:
            f = self.path / "databricks.yml"
            if not f.exists():
                self._dab = {}
            else:
                import yaml
                self._dab = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        return self._dab

    @property
    def bundle(self) -> str:
        """bundle name, from databricks.yml, falling back to the profile then the repo name."""
        b = (self.dab.get("bundle") or {}).get("name")
        return b or self.d.get("bundle") or self.repo.replace("-", "_")

    @property
    def targets(self) -> list[str]:
        return sorted((self.dab.get("targets") or {}).keys())

    def variables(self, target: str | None = None) -> dict:
        """the resolved variable map for one deploy target.

        precedence - target variables override the top level default, which is what the
        databricks cli itself does. a variable declared with no default and not set by the
        target stays unresolved and is reported, never guessed.
        """
        target = target or self.d["target"]
        out = {}
        for k, v in (self.dab.get("variables") or {}).items():
            if isinstance(v, dict):
                if v.get("default") is not None:
                    out[k] = str(v["default"])
            elif v is not None:
                out[k] = str(v)
        tv = ((self.dab.get("targets") or {}).get(target) or {}).get("variables") or {}
        for k, v in tv.items():
            if v is not None:
                out[k] = str(v)
        return out

    # ---------------------------------------------------------------- substitution
    def resolve(self, s: str, target: str | None = None) -> str:
        """substitute ${var.x}, ${bundle.target}, ${bundle.name} and ${workspace.*}.

        an unknown reference is left verbatim so the caller can see and report it rather
        than silently accepting a half-resolved name.
        """
        if not isinstance(s, str) or "${" not in s:
            return s
        target = target or self.d["target"]
        v = self.variables(target)
        known = {f"var.{k}": val for k, val in v.items()}
        known["bundle.target"] = target
        known["bundle.name"] = self.bundle
        known["bundle.environment"] = target
        known["workspace.current_user.userName"] = self.d["email"]
        known["workspace.host"] = self.d["workspace"]
        return _VAR.sub(lambda m: known.get(m.group(1), m.group(0)), s)

    def unresolved(self, s: str) -> list[str]:
        return _VAR.findall(s) if isinstance(s, str) else []

    def resolve_all(self, items, target: str | None = None) -> tuple[list[str], list[str]]:
        """returns (resolved, still_templated). never silently drops."""
        ok, bad = [], []
        for s in items:
            r = self.resolve(s, target)
            (bad if "${" in r else ok).append(r)
        return ok, bad

    # ---------------------------------------------------------------- store
    @property
    def store(self) -> str:
        return f"{self.d['store_catalog']}.{self.d['store_schema']}.qa_test_result"

    def table(self, name: str) -> str:
        return f"{self.d['store_catalog']}.{self.d['store_schema']}.{name}"

    def summary(self) -> dict:
        v = self.variables()
        return {
            "repo": self.repo, "org": self.d["org"], "path": str(self.path),
            "path_exists": self.path.exists(), "bundle": self.bundle,
            "targets": self.targets, "target": self.d["target"],
            "catalog": self.d["catalog"], "n_variables": len(v), "variables": v,
        }


def main():
    import sys
    repo = sys.argv[1] if len(sys.argv) > 1 else "edh-enterprise-accounting-deng"
    print(json.dumps(Profile.load(repo).summary(), indent=1))
    print("profiles on disk -", Profile.list_profiles() or "(none, defaults synthesised)")


if __name__ == "__main__":
    main()
