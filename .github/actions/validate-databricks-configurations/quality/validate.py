"""
Databricks YAML and SQL Validator
Validates Databricks resource YAML files against JSON schemas and
SQL files against sqlfluff and custom rules, outputting results
in SonarQube Generic Issue format for pipeline enforcement.
"""

import os
import sys
import json
import time
import yaml
import argparse
import subprocess
import jsonschema
from jsonschema import validate, Draft7Validator
import re
from pathlib import Path


SCHEMA_DIR = Path(__file__).parent / "schemas"
RESOURCES_DIR = "resources"
SRC_DIR = "src"
SCAN_DIRS = {RESOURCES_DIR, SRC_DIR}
FILE_NAMING_PATTERN = re.compile(r'^[a-z][a-z0-9_-]*\.ya?ml$')
SQL_FILE_NAMING_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_]*\.sql$')

# Flags identifiers with uppercase letters mid-word e.g. qc_order_line_Status_name
MIXED_CASE_IDENTIFIER_PATTERN = re.compile(r'\b([a-z][a-z0-9]*(?:_[a-z0-9]+)*[A-Z][a-zA-Z0-9_]*)\b')

# Flags table references in FROM/JOIN that are missing a valid catalog prefix.
# Two valid forms are accepted:
#   1. <catalog>_<suffix(es)>.<schema>.<table>  e.g. iplegal_{env}.schema.table
#                                                    iplegal_{env}_pk.schema.table
#                                                    iplegal_dev.schema.table
#                                                    enterprise_{prd}_rw.schema.table
#   2. <schema>.<table>                          e.g. gold_demand_planning.forecast_scenario
# Only flags three-part references where the catalog has NO underscore suffix at all.
MISSING_CATALOG_PATTERN = re.compile(
    r'(?:FROM|JOIN)\s+'
    r'(?!\w+(?:_[\w{}]+)+\.)'
    r'([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){2})'
    r'(?:\s|$)',
    re.IGNORECASE
)

# SQL keywords that introduce a table/view reference
# Used by the malformed {env} placeholder check
SQL_DDL_DML_KEYWORDS = re.compile(
    r'\b(?:FROM|JOIN|CREATE(?:\s+OR\s+REPLACE)?(?:\s+(?:TABLE|VIEW|LIVE\s+TABLE|LIVE\s+VIEW|STREAMING\s+LIVE\s+TABLE))?|'
    r'DROP(?:\s+(?:TABLE|VIEW))?|INSERT\s+INTO|UPDATE|MERGE\s+INTO)\b',
    re.IGNORECASE
)

# Matches a valid catalog reference — catalog must have at least one _<suffix> segment.
# Accepts any of:
#   iplegal_{env}.          single suffix with braces
#   iplegal_dev.            single plain suffix
#   iplegal_{env}_pk.       multiple suffixes, mixed
#   enterprise_{prd}_rw.    multiple suffixes
VALID_ENV_PATTERN = re.compile(r'^\w+(?:_[\w{}]+)+\.', re.IGNORECASE)

# Matches any token that contains _{ (has an opening brace after underscore)
HAS_OPENING_BRACE = re.compile(r'\w+_\{', re.IGNORECASE)

# Valid top-level SQL statement starters for Databricks SQL files
VALID_STATEMENT_STARTERS = re.compile(
    r'^\s*(?:SELECT|INSERT|UPDATE|DELETE|MERGE|CREATE|DROP|ALTER|TRUNCATE|WITH|CACHE|REFRESH|ANALYZE|DESCRIBE|EXPLAIN|USE|SET|SHOW|OPTIMIZE|VACUUM|COMMENT|\{\{)',
    re.IGNORECASE
)

# Severity mapping aligned to SonarQube DCE 2026.1.2 (no Bug/Code Smell types)
SONAR_SEVERITY_MAP = {
    "error": "BLOCKER",
    "warning": "HIGH",
    "info": "LOW"
}

# sqlfluff rule to SonarQube 2026.1.2 severity mapping
# Rule codes are for sqlfluff 4.2.0+ (v2+ renamed all legacy L-codes)
SQLFLUFF_SEVERITY_MAP = {
    "LT01": "LOW",    # Trailing whitespace and spacing (formerly L001, L005, L006)
    "LT02": "LOW",    # Indentation (formerly L002, L003, L004)
    "CP01": "HIGH",   # Keyword casing (formerly L010)
    "ST06": "HIGH",   # SELECT wildcard column ordering (formerly L034/L036)
    "PRS":  "LOW",    # Parse warning — sqlfluff could not fully parse the file
}

# Allowlist of sqlfluff rule codes we register in RULES_REGISTRY and report to SonarQube.
# Any code returned by sqlfluff that is NOT in this set is silently skipped.
# This prevents SonarQube from crashing when sqlfluff returns unexpected or new rule codes.
KNOWN_SQLFLUFF_RULES = set(SQLFLUFF_SEVERITY_MAP.keys())

# Map schema file to the resource type it validates
SCHEMA_MAP = {
    "pipelines": "databricks-pipeline-schema.json",
    "jobs": "databricks-job-schema.json"
}

# Rule registry — required by SonarQube generic issue format (10.3+)
# Each rule must define id, name, description, engineId, cleanCodeAttribute and impacts
RULES_REGISTRY = [
    {
        "id": "databricks:file-naming-convention",
        "name": "File naming convention",
        "description": "Resource files must use lowercase letters, numbers, hyphens and underscores only.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]
    },
    {
        "id": "databricks:yaml-parse-error",
        "name": "YAML parse error",
        "description": "YAML file could not be parsed. Check for syntax errors.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "RELIABILITY", "severity": "BLOCKER"}]
    },
    {
        "id": "databricks:pipelines-schema-violation",
        "name": "DLT Pipeline schema violation",
        "description": "DLT Pipeline resource YAML does not comply with the required schema.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "RELIABILITY", "severity": "BLOCKER"}]
    },
    {
        "id": "databricks:jobs-schema-violation",
        "name": "Job schema violation",
        "description": "Job resource YAML does not comply with the required schema.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "RELIABILITY", "severity": "BLOCKER"}]
    },
    {
        "id": "databricks:sql-file-naming-convention",
        "name": "SQL file naming convention",
        "description": "SQL files must use lowercase letters, numbers and underscores only.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]
    },
    {
        "id": "databricks:sql-lt01",
        "name": "Trailing whitespace and spacing",
        "description": "SQL files should not contain trailing whitespace or incorrect spacing.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "FORMATTED",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "LOW"}]
    },
    {
        "id": "databricks:sql-lt02",
        "name": "Incorrect indentation",
        "description": "SQL indentation must be consistent throughout the file.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "FORMATTED",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "LOW"}]
    },
    {
        "id": "databricks:sql-cp01",
        "name": "SQL keyword casing",
        "description": "SQL keywords must be uppercase (e.g. SELECT, FROM, WHERE, AND).",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]
    },
    {
        "id": "databricks:sql-st06",
        "name": "SELECT wildcard column ordering",
        "description": "Wildcard expressions should come before other select targets.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "EFFICIENT",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]
        },
    {
        "id": "databricks:sql-missing-catalog-prefix",
        "name": "Missing catalog prefix",
        "description": "Table references must include a catalog prefix ending with _{env} (e.g. enterprise_{env}, iplegal_{env}, gold_{env}).",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "COMPLETE",
        "impacts": [{"softwareQuality": "RELIABILITY", "severity": "HIGH"}]
    },
    {
        "id": "databricks:sql-malformed-env-placeholder",
        "name": "Malformed {env} placeholder",
        "description": "Catalog references must use the exact placeholder {env} (e.g. iplegal_{env}.schema.table). Variants like {env, env}, {ENV} or { env } are invalid.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "RELIABILITY", "severity": "BLOCKER"}]
        },
    {
        "id": "databricks:sql-naming-convention",
        "name": "SQL naming convention",
        "description": "Identifiers must use snake_case (lowercase only). No uppercase letters mid-word.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "IDENTIFIABLE",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "HIGH"}]
    },
    {
        "id": "databricks:sql-prs",
        "name": "SQL parse warning",
        "description": "sqlfluff could not fully parse this SQL file. Check for unsupported syntax or dialect issues.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "MAINTAINABILITY", "severity": "LOW"}]
        },
    {
        "id": "databricks:sql-query-structure",
        "name": "SQL query structure violation",
        "description": "SQL file contains structural issues: unbalanced parentheses, empty statements, invalid statement type, or missing semicolon terminator.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "CONVENTIONAL",
        "impacts": [{"softwareQuality": "RELIABILITY", "severity": "HIGH"}]
    },
    {
        "id": "databricks:sql-lint-not-run",
        "name": "SQL linter did not run",
        "description": "sqlfluff did not produce a report for this file, so no SQL lint rule was applied to it. An unlinted file is not a clean file.",
        "engineId": "databricks-schema-validator",
        "cleanCodeAttribute": "COMPLETE",
        "impacts": [{"softwareQuality": "RELIABILITY", "severity": "BLOCKER"}]
    },
]


def load_yaml(filepath):
    with open(filepath, "r") as f:
        return yaml.safe_load(f)


def load_schema(schema_filename):
    schema_path = SCHEMA_DIR / schema_filename
    with open(schema_path, "r") as f:
        return json.load(f)


def get_line_number(filepath, keyword):
    """Best-effort line number lookup for a keyword in a YAML file."""
    with open(filepath, "r") as f:
        for i, line in enumerate(f, start=1):
            if keyword in line:
                return i
    return 1


def detect_resource_types(data):
    """
    Detect ALL resource types present in the YAML file.
    A single YAML file can define both 'pipelines' and 'jobs' under resources
    (e.g. a combined pipeline + job definition file like the DRR platinum sample).
    Returns a list of resource type strings found, e.g. ['pipelines', 'jobs'].
    Returns an empty list if no known resource types are found.
    """
    resources = data.get("resources", {})
    return [rt for rt in SCHEMA_MAP.keys() if rt in resources]


def validate_filename(filepath):
    """Validate file naming convention for files inside the resources/ directory."""
    issues = []
    path = Path(filepath)

    # Only validate files inside the resources/ directory
    if RESOURCES_DIR not in path.parts:
        return issues

    if not FILE_NAMING_PATTERN.match(path.name):
        issues.append(make_issue(
            filepath=str(filepath),
            rule_id="databricks:file-naming-convention",
            message=f"File '{path.name}' does not follow the naming convention. Use lowercase letters, numbers, hyphens and underscores only. Example: coa-load-05-business-line.yml",
            line=1
        ))
    return issues


def resolve_friendly_message(error, schema):
    """
    Resolve a human-friendly error message from the schema's errorMessage keyword.

    JSON Schema Draft-07 does not natively support 'errorMessage', so Draft7Validator
    returns raw messages like "'target' is a required property". This function walks
    the schema definitions to find the matching errorMessage entry and returns it
    instead. Falls back to the raw jsonschema message if no custom message is found.

    Supported error types:
      - 'required'     : looks up errorMessage.required.<field> on the failing object
      - 'pattern'      : looks up errorMessage on the property definition
      - 'minLength'    : looks up errorMessage on the property definition
      - 'minItems'     : looks up errorMessage on the property definition
      - 'minProperties': looks up errorMessage on the containing schema
      - 'type'         : looks up errorMessage on the property definition
    """
    validator_name = error.validator          # e.g. 'required', 'pattern', 'type'
    path          = list(error.absolute_path) # e.g. ['resources', 'pipelines', 'my_pipeline']
    schema_path   = list(error.absolute_schema_path) # path into the schema itself

    # ── Walk the schema to the sub-schema that raised the error ──────────────
    # We follow $ref resolution manually through 'definitions'.
    def resolve_ref(ref_schema, root_schema):
        """Resolve a $ref string to its target sub-schema."""
        if '$ref' not in ref_schema:
            return ref_schema
        ref = ref_schema['$ref']  # e.g. '#/definitions/pipeline'
        if ref.startswith('#/'):
            parts = ref[2:].split('/')
            node = root_schema
            for part in parts:
                node = node.get(part, {})
            return node
        return ref_schema

    def walk_schema_to_path(data_path, root_schema):
        """
        Walk the schema following the data path, resolving $refs along the way.
        Returns the sub-schema at the end of the path, or None if not found.
        Handles integer indices (array items) by following the 'items' sub-schema.
        """
        node = root_schema
        for key in data_path:
            node = resolve_ref(node, root_schema)
            if isinstance(key, int):
                # Array index — follow 'items' sub-schema
                if 'items' in node:
                    node = node['items']
                else:
                    return None
            elif 'properties' in node and str(key) in node['properties']:
                node = node['properties'][str(key)]
            elif 'additionalProperties' in node:
                node = node['additionalProperties']
            else:
                return None
        return resolve_ref(node, root_schema)

    # ── required violation: "'<field>' is a required property" ───────────────
    if validator_name == 'required':
        # The missing field name is in error.validator_value (list) and error.message
        missing_field = None
        match = re.search(r"'([^']+)' is a required property", error.message)
        if match:
            missing_field = match.group(1)

        if missing_field:
            # The parent object schema is at the current data path
            parent_schema = walk_schema_to_path(path, schema)
            if parent_schema:
                parent_schema = resolve_ref(parent_schema, schema)
                err_msg = (
                    parent_schema
                    .get('errorMessage', {})
                    .get('required', {})
                    .get(missing_field)
                )
                if err_msg:
                    return err_msg

    # ── pattern / minLength / minItems / type violation on a known property ──
    elif validator_name in ('pattern', 'minLength', 'minItems', 'minProperties', 'type'):
        prop_schema = walk_schema_to_path(path, schema)
        if prop_schema:
            prop_schema = resolve_ref(prop_schema, schema)
            err_msg = prop_schema.get('errorMessage')
            if isinstance(err_msg, str) and err_msg:
                return err_msg

    # ── Fallback: return the raw jsonschema message ───────────────────────────
    return error.message


def validate_file(filepath):
    """
    Validate a single YAML file and return a list of SonarQube issues.
    Supports files that define both 'pipelines' and 'jobs' under resources
    in a single YAML — each resource type is validated against its own schema.
    """
    issues = []

    try:
        data = load_yaml(filepath)
    except yaml.YAMLError as e:
        issues.append(make_issue(
            filepath=str(filepath),
            rule_id="databricks:yaml-parse-error",
            message=f"Failed to parse YAML file: {e}",
            line=1
        ))
        return issues

    if not data:
        return issues

    resource_types = detect_resource_types(data)

    if not resource_types:
        # Not a resource file we validate — skip silently
        return issues

    # Validate each resource type found in the file against its own schema
    for resource_type in resource_types:
        schema_filename = SCHEMA_MAP[resource_type]
        schema = load_schema(schema_filename)

        # Build a scoped data view containing only this resource type so the
        # schema validator sees exactly what it expects at the top level
        scoped_data = {
            "resources": {
                resource_type: data["resources"][resource_type]
            }
        }

        validator = Draft7Validator(schema)
        errors = sorted(validator.iter_errors(scoped_data), key=lambda e: list(e.path))

        for error in errors:
            # Resolve a friendly message from the schema's errorMessage keyword.
            # Draft7Validator ignores errorMessage natively, so we look it up manually.
            message = resolve_friendly_message(error, schema)

            # Try to get a friendly field name from the path for line-number lookup
            field = list(error.path)[-1] if error.path else "unknown"
            line = get_line_number(filepath, str(field))

            issues.append(make_issue(
                filepath=str(filepath),
                rule_id=f"databricks:{resource_type}-schema-violation",
                message=message,
                line=line
            ))

    return issues



def make_issue(filepath, rule_id, message, line):
    return {
        "ruleId": rule_id,
        "primaryLocation": {
            "message": message,
            "filePath": filepath.replace("\\", "/"),
            "textRange": {
                "startLine": line
            }
        }
    }


def _mapping(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return d.get("mapping", d) if isinstance(d, dict) else {}


OVERWRITE_SWITCH_RULE = {
    "id": "databricks:overwrite-switch-plain-copy",
    "name": "Overwrite switch with plain copies",
    "description": "A config that moves from type1 or type2 to merge_strategy overwrite writes each plain copy "
                   "in its source type. type1 MERGE cast it into the target type, overwrite does not, so Delta "
                   "refuses any type change (DELTA_FAILED_TO_MERGE_FIELDS) and the job fails on its next run. "
                   "Give each copy a target_data_type, or a try_cast expression, unless types are proven same.",
    "engineId": "databricks-schema-validator",
    "cleanCodeAttribute": "LOGICAL",
    "impacts": [{"softwareQuality": "RELIABILITY", "severity": "HIGH"}]
}


def _plain_copies(m):
    """Target columns a config writes by plain copy - copy_columns items and type copy without
    target_data_type, last writer per column, minus columns a source-level expression casts."""
    last = {}
    for t in m.get("transformations") or []:
        if not isinstance(t, dict):
            continue
        for c in t.get("copy_columns") or []:
            last[str(c).strip("`").lower()] = str(c).strip("`")
        tc = t.get("target_column")
        if not tc:
            continue
        plain = str(t.get("type", "")).lower() == "copy" and t.get("source_column") and "target_data_type" not in t
        last[str(tc).strip("`").lower()] = str(t["source_column"]).strip("`") if plain else None
    cast = {str(e.get("target_column") or e.get("source_column", "")).strip("`").lower()
            for st in m.get("source_tables") or [] if isinstance(st, dict)
            for k in ("expressions", "data_type_casts") for e in st.get(k) or [] if isinstance(e, dict)}
    return sorted(c for c, src in last.items() if src and src.lower() not in cast)


def _strategy(m):
    return str(m.get("merge_strategy", "")).strip().lower()


def validate_overwrite_switch(input_dir, base_ref):
    """Configs under config/ that are overwrite now and type1 or type2 at base_ref, with plain copies.
    Returns (issues, armed). armed False when base_ref is not a commit in this checkout."""
    def git(*a):
        return subprocess.run(["git", "-C", str(input_dir), *a], capture_output=True, timeout=60)
    if git("rev-parse", "--verify", "--quiet", base_ref + "^{commit}").returncode != 0:
        return [], False
    issues = []
    config_dir = os.path.join(input_dir, "config")
    for root, _, files in os.walk(config_dir):
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            path = os.path.join(root, name)
            try:
                m = _mapping(path)
            except (ValueError, OSError):
                continue
            if not isinstance(m, dict) or _strategy(m) != "overwrite":
                continue
            rel = os.path.relpath(path, input_dir).replace("\\", "/")
            old = git("show", f"{base_ref}:{rel}")
            if old.returncode != 0:
                continue  # new config, nothing switched
            try:
                om = json.loads(old.stdout.decode("utf-8", "replace"))
                om = om.get("mapping", om) if isinstance(om, dict) else {}
            except ValueError:
                continue
            was = _strategy(om) if isinstance(om, dict) else ""
            if was not in ("type1", "type2"):
                continue
            cols = _plain_copies(m)
            if cols:
                shown = ", ".join(cols[:8]) + (f" (+{len(cols) - 8} more)" if len(cols) > 8 else "")
                issues.append(make_issue(
                    rel, OVERWRITE_SWITCH_RULE["id"],
                    f"merge_strategy {was} -> overwrite with {len(cols)} plain copies ({shown}). "
                    f"overwrite writes source type, Delta refuses a type change. "
                    f"cast each copy with target_data_type or try_cast, unless types are proven same.",
                    get_line_number(path, "merge_strategy")))
    return issues, True


def find_sql_files(directory):
    """Recursively find SQL files inside src/ folder."""
    base = Path(directory)
    target = base / SRC_DIR
    if target.exists():
        return list(target.rglob("*.sql"))
    return []


def validate_sql_filename(filepath):
    """Validate SQL file naming convention — lowercase, underscores only."""
    issues = []
    path = Path(filepath)
    if not SQL_FILE_NAMING_PATTERN.match(path.name):
        issues.append(make_issue(
            filepath=str(filepath),
            rule_id="databricks:sql-file-naming-convention",
            message=f"File '{path.name}' does not follow naming convention. Use lowercase letters, numbers and underscores only. Example: onetime_update.sql",
            line=1
        ))
    return issues


# Did the SQL lint arm actually run? A baseline and a gate verdict are only worth the
# measurement behind them. sqlfluff can exit without a report, and an empty report reads
# exactly like a clean file, so count the files it failed on and make the count decide.
SQLFLUFF_RUN_STATS = {"files_seen": 0, "files_linted": 0, "files_failed": 0, "failures": []}

SQLFLUFF_TIMEOUT_SECONDS = 300


def record_sqlfluff_failure(filepath, reason):
    """Remember that one file never reached the linter, and why."""
    SQLFLUFF_RUN_STATS["files_failed"] += 1
    SQLFLUFF_RUN_STATS["failures"].append((str(filepath), reason))
    print(f"  ERROR: sqlfluff did not lint {filepath} - {reason}")
    print("         SQL lint rules were NOT applied to this file. It is unmeasured, not clean.")


def sqlfluff_failure_issues():
    """One BLOCKER issue for each file the linter failed on.

    The counter alone only reaches an operator who reads the console. The SonarQube report
    is what the pipeline gate reads, so the same failure has to appear there as an issue."""
    return [
        make_issue(
            filepath=path,
            rule_id="databricks:sql-lint-not-run",
            message=f"sqlfluff produced no report for this file - {reason}. No SQL lint rule ran against it, so it is unmeasured, not clean.",
            line=1,
        )
        for path, reason in SQLFLUFF_RUN_STATS["failures"]
    ]


def validate_sql_with_sqlfluff(filepath):
    """Run sqlfluff lint on a SQL file and return SonarQube issues."""
    issues = []
    sqlfluff_config = Path(__file__).parent / ".sqlfluff"
    SQLFLUFF_RUN_STATS["files_seen"] += 1

    try:
        result = subprocess.run(
            [sys.executable, "-m", "sqlfluff", "lint", "--format", "json", "--config", str(sqlfluff_config), str(filepath)],
            capture_output=True,
            text=True,
            timeout=SQLFLUFF_TIMEOUT_SECONDS
        )
        # sqlfluff prints an empty JSON list for a clean file, so no report at all means it
        # never got as far as linting. An invalid option in .sqlfluff does exactly that.
        # Falling through here would skip the whole SQL lint arm in silence.
        if not result.stdout.strip():
            stderr_tail = (result.stderr or "").strip().splitlines()
            detail = stderr_tail[-1] if stderr_tail else "no output on stderr"
            record_sqlfluff_failure(filepath, f"exit {result.returncode}, no report - {detail}")
            return issues
        if result.stdout:
            lint_results = json.loads(result.stdout)
            SQLFLUFF_RUN_STATS["files_linted"] += 1
            for file_result in lint_results:
                for violation in file_result.get("violations", []):
                    rule_code = violation.get("code", "UNKNOWN")

                                        # Skip any rule code not in our known allowlist — prevents
                    # SonarQube from crashing on unregistered rule IDs
                    if rule_code not in KNOWN_SQLFLUFF_RULES:
                        print(f"  ⚠️  Skipping unregistered sqlfluff rule '{rule_code}' — not in KNOWN_SQLFLUFF_RULES")
                        continue

                    # Ignore PRS warnings caused by Databricks-specific CLUSTER BY AUTO
                    # syntax that sqlfluff does not support
                    description = violation.get("description", "")
                    if rule_code == "PRS" and "CLUSTER BY AUTO" in description.upper():
                        continue

                    issues.append(make_issue(
                        filepath=str(filepath),
                        rule_id=f"databricks:sql-{rule_code.lower()}",
                        message=f"[{rule_code}] {violation.get('description', 'SQL style violation')}",
                        line=violation.get("start_line_no", 1)
                    ))
    except subprocess.TimeoutExpired:
        record_sqlfluff_failure(filepath, f"no result after {SQLFLUFF_TIMEOUT_SECONDS} seconds")
    except FileNotFoundError:
        record_sqlfluff_failure(filepath, "sqlfluff is not installed in this interpreter")
    except json.JSONDecodeError:
        record_sqlfluff_failure(filepath, "the report was not valid JSON")

    return issues


def _blank_sql_strings_and_comments(sql):
    """Blank SQL string literals and comments in a single left-to-right pass,
    preserving newlines for line-number accuracy.

    String literals handle both Spark escapes: doubled quotes and
    backslash-escaped quotes. Handling strings and comments together means a
    comment marker or semicolon inside a string is not mistaken for a real
    comment/terminator, and a quote inside a comment is not mistaken for a
    string literal.
    """
    token = re.compile(
        r"'(?:[^'\\]|\\.|'')*'"     # string literal (handles '' and \' escapes)
        r"|--[^\n]*"                 # line comment
        r"|/\*.*?\*/",               # block comment
        re.DOTALL,
    )

    def _repl(m):
        tok = m.group(0)
        newlines = "\n" * tok.count("\n")
        return ("''" + newlines) if tok.startswith("'") else newlines

    return token.sub(_repl, sql)


def validate_sql_query_structure(filepath):
    """Validate SQL query structure — balanced parentheses, valid statement types,
    non-empty statements and semicolon terminators."""
    issues = []

    with open(filepath, "r") as f:
        content = f.read()

    # ── Strip single-line comments (-- ...) and block comments (/* ... */) ──
    content_no_comments = re.sub(r'--[^\n]*', '', content)
    content_no_comments = re.sub(r'/\*.*?\*/', '', content_no_comments, flags=re.DOTALL)

    # ── Strip string literals to avoid false positives inside quoted values ──
    content_clean = _blank_sql_strings_and_comments(content)

    # ── Split into individual statements on semicolons ──────────────────────
    raw_statements = content_clean.split(';')

    # Rebuild original line numbers by tracking newlines
    original_lines = content.split('\n')
    line_cursor = 1

    for stmt_index, stmt in enumerate(raw_statements):
        stripped = stmt.strip()

        # Skip empty trailing segment after last semicolon
        if not stripped:
            line_cursor += stmt.count('\n')
            continue

        stmt_start_line = line_cursor
        line_cursor += stmt.count('\n')

        # ── Rule 1: Statement must start with a valid SQL keyword ────────────
        if not VALID_STATEMENT_STARTERS.match(stripped):
            first_word = stripped.split()[0] if stripped.split() else stripped[:20]
            issues.append(make_issue(
                filepath=str(filepath),
                rule_id="databricks:sql-query-structure",
                message=f"Statement starting with '{first_word}' is not a recognised SQL statement type. "
                        f"Expected one of: SELECT, INSERT, UPDATE, DELETE, MERGE, CREATE, DROP, ALTER, WITH, {{{{ etc.",
                line=stmt_start_line
            ))

        # ── Rule 2: Balanced parentheses ─────────────────────────────────────
        depth = 0
        for char_idx, ch in enumerate(stripped):
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
            if depth < 0:
                # More closing than opening
                issues.append(make_issue(
                    filepath=str(filepath),
                    rule_id="databricks:sql-query-structure",
                    message=f"Unmatched closing parenthesis ')' detected in statement at line {stmt_start_line}.",
                    line=stmt_start_line
                ))
                break
        if depth > 0:
            issues.append(make_issue(
                filepath=str(filepath),
                rule_id="databricks:sql-query-structure",
                message=f"Unclosed parenthesis '(' detected — {depth} opening parenthesis(es) never closed in statement at line {stmt_start_line}.",
                line=stmt_start_line
            ))

    # ── Rule 3: File must contain at least one valid statement ───────────────
    non_empty = [s.strip() for s in raw_statements if s.strip()]
    if not non_empty:
        issues.append(make_issue(
            filepath=str(filepath),
            rule_id="databricks:sql-query-structure",
            message="SQL file contains no executable statements. File appears to be empty or contains only comments.",
            line=1
        ))


    return issues


def validate_sql_custom_rules(filepath):
    """Run custom regex-based SQL rules not covered by sqlfluff."""
    issues = []

    with open(filepath, "r") as f:
        lines = f.readlines()

    for i, line in enumerate(lines, start=1):
        stripped = line.strip()

                                # Skip comment lines
        if stripped.startswith("--") or stripped.startswith("/*"):
            continue

        # Strip string literals before checking to avoid false positives
        line_no_strings = re.sub(r"'(?:[^'\\]|\\.|'')*'", "''", line)

        # Rule: Missing catalog prefix — two-part reference without _{env} catalog
        for match in MISSING_CATALOG_PATTERN.findall(line):
            issues.append(make_issue(
                filepath=str(filepath),
                rule_id="databricks:sql-missing-catalog-prefix",
                message=f"Table reference '{match}' is missing the catalog prefix. Expected format: <catalog>_{{env}}.{match} (e.g. enterprise_{{env}}.{match})",
                line=i
            ))

        # Rule: Malformed {env} placeholder — e.g. {env, env}, {ENV}, { env }, missing }
        # After a DDL/DML keyword, grab the next non-keyword token and validate it
        if SQL_DDL_DML_KEYWORDS.search(line):
            tokens = line.split()
            for token in tokens:
                if SQL_DDL_DML_KEYWORDS.match(token) or token.upper() in (
                    'OR', 'REPLACE', 'TABLE', 'VIEW', 'LIVE', 'STREAMING', 'INTO'
                ):
                    continue
                if not HAS_OPENING_BRACE.search(token):
                    continue
                clean_token = token.rstrip(',(;)')
                if not VALID_ENV_PATTERN.match(clean_token):
                    issues.append(make_issue(
                        filepath=str(filepath),
                        rule_id="databricks:sql-malformed-env-placeholder",
                        message=f"Malformed placeholder in '{clean_token}'. Use the exact form _{{env}}. in catalog references (e.g. iplegal_{{env}}.schema.table)",
                        line=i
                    ))

        # Rule: Naming convention — mixed case identifier e.g. qc_order_line_Status_name
        for match in MIXED_CASE_IDENTIFIER_PATTERN.findall(line_no_strings):
            issues.append(make_issue(
                filepath=str(filepath),
                rule_id="databricks:sql-naming-convention",
                message=f"Identifier '{match}' violates naming convention. Use snake_case (lowercase only). Example: qc_order_line_status_name",
                line=i
            ))

    return issues


def find_yaml_files(directory):
    """Recursively find YAML files only inside resources/ and src/ folders."""
    base = Path(directory)
    yaml_files = []
    for scan_dir in SCAN_DIRS:
        target = base / scan_dir
        if target.exists():
            yaml_files += list(target.rglob("*.yml")) + list(target.rglob("*.yaml"))
    return yaml_files


GRANDFATHER_WHY = (
    "Blocking issue counts measured when this repository adopted the gate, keyed by file and "
    "rule. The gate fails on a count above these, so inherited debt does not block every build "
    "while a new instance of the same defect does. Never regenerate this from the run being "
    "judged - freeze it deliberately with --freeze-grandfather-file and review the diff."
)


# The baseline document format. Bump it when a later reader has to branch on the shape.
GRANDFATHER_ENVELOPE_VERSION = 2

BASELINE_DRIFT_WHY = (
    "A baseline is a count of defects under one rule set. The linter version, the linter "
    "config and the rule allowlist all decide that count, so the same file can be clean "
    "under one envelope and fail under the next. Counts from two envelopes are not "
    "comparable, so the envelope is stamped into the baseline and checked on every judged run."
)


def file_sha256(path):
    """A short content fingerprint, or None when the file is not readable."""
    try:
        import hashlib

        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()[:16]
    except OSError:
        return None


def detect_sqlfluff_version():
    """The sqlfluff version this run lints with, or None when sqlfluff is absent.

    validate_sql_with_sqlfluff runs sqlfluff under sys.executable, so the package metadata
    in this interpreter names the build that produced the counts."""
    try:
        from importlib.metadata import version

        return version("sqlfluff")
    except Exception:
        pass
    try:
        # Fall back for an install that carries no metadata, a vendored copy for example.
        result = subprocess.run(
            [sys.executable, "-m", "sqlfluff", "--version"],
            capture_output=True,
            text=True,
            timeout=SQLFLUFF_TIMEOUT_SECONDS,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip().split()[-1]
    except Exception:
        pass
    return None


def detect_git_sha(input_dir):
    """The commit the counts were measured on, or None outside a git checkout."""
    try:
        result = subprocess.run(
            ["git", "-C", str(input_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except Exception:
        pass
    return None


def blocking_rule_severities():
    """Rule id to worst severity, for every rule the gate can block on.

    This is the set that turns an issue into a build failure, so a change to it changes the
    counts as much as a linter upgrade does."""
    order = ["LOW", "MEDIUM", "HIGH", "BLOCKER"]
    severities = {}
    for rule in RULES_REGISTRY:
        worst = max(
            (impact["severity"] for impact in rule.get("impacts", [])),
            key=lambda s: order.index(s),
            default="LOW",
        )
        if worst in {"HIGH", "BLOCKER"}:
            severities[rule["id"]] = worst
    return severities


def current_envelope(input_dir):
    """Everything that decides a count, recorded beside the count itself."""
    config_path = Path(__file__).parent / ".sqlfluff"
    return {
        "envelope_version": GRANDFATHER_ENVELOPE_VERSION,
        "sqlfluff_version": detect_sqlfluff_version(),
        "sqlfluff_config_sha256": file_sha256(config_path),
        "sqlfluff_rules_allowed": sorted(KNOWN_SQLFLUFF_RULES),
        "blocking_rules": blocking_rule_severities(),
        "validator_sha256": file_sha256(Path(__file__)),
        "python_version": ".".join(str(part) for part in sys.version_info[:3]),
        "frozen_at_git_sha": detect_git_sha(input_dir),
        "frozen_by_build": os.environ.get("BUILD_URL") or os.environ.get("BUILD_TAG"),
    }


def report_envelope_drift(frozen_meta, current_meta, path, allow_drift):
    """Compare the frozen envelope with this run and decide whether the counts mean anything.

    Three outcomes, and each one names the failure it accepts.
      stop    - the linter version or the linter config moved, so no count is comparable.
      hold    - a blocking rule was added since the freeze, so its debt is not net-new.
      warn    - everything else, where the count still means what it says.
    Returns the set of rule ids to hold out of the regression test."""
    held = set()

    if frozen_meta.get("envelope_version") is None:
        print(f"\nWARNING - {path} was frozen before the validator stamped its envelope.")
        print("This run cannot prove the counts came from the same linter, config or rule set.")
        print("Refreeze it with --freeze-grandfather-file to stamp the envelope.")
        return held

    stops = []
    for field, label in (
        ("sqlfluff_version", "sqlfluff version"),
        ("sqlfluff_config_sha256", ".sqlfluff config fingerprint"),
    ):
        was, now = frozen_meta.get(field), current_meta.get(field)
        if was is not None and now is not None and was != now:
            stops.append(f"  {label}  {was} -> {now}")

    frozen_rules = set(frozen_meta.get("sqlfluff_rules_allowed") or [])
    current_rules = set(current_meta.get("sqlfluff_rules_allowed") or [])
    if frozen_rules:
        for code in sorted(current_rules - frozen_rules):
            print(f"\nWARNING - sqlfluff rule {code} was added to the allowlist after {path} "
                  "was frozen.")
            print("Every violation of it is inherited debt the baseline never measured, so this "
                  "run reports it and does not block on it.")
            print("Refreeze the baseline to start ratcheting it down.")
            held.add(f"databricks:sql-{code.lower()}")
        for code in sorted(frozen_rules - current_rules):
            print(f"\nWARNING - sqlfluff rule {code} was removed from the allowlist after {path} "
                  "was frozen.")
            print("Its baseline entries can never be hit again. Prune them at the next refreeze.")

    frozen_blocking = frozen_meta.get("blocking_rules") or {}
    current_blocking = current_meta.get("blocking_rules") or {}
    if frozen_blocking:
        for rule_id in sorted(set(current_blocking) - set(frozen_blocking)):
            print(f"\nWARNING - rule {rule_id} became blocking after {path} was frozen. This run "
                  "reports it and does not block on it.")
            held.add(rule_id)
        for rule_id in sorted(set(frozen_blocking) - set(current_blocking)):
            print(f"\nWARNING - rule {rule_id} stopped being blocking after {path} was frozen. "
                  "Its baseline entries now look improved without anyone fixing them.")

    for field, label in (
        ("python_version", "python version"),
        ("validator_sha256", "validate.py fingerprint"),
    ):
        was, now = frozen_meta.get(field), current_meta.get(field)
        if was is not None and now is not None and was != now:
            print(f"\nWARNING - {label} moved since the freeze, {was} -> {now}. No rule change "
                  "is proven from that alone, so this run continues.")

    if not stops:
        print(f"Ratchet: envelope matches - sqlfluff {current_meta.get('sqlfluff_version')}, "
              f"config {current_meta.get('sqlfluff_config_sha256')}.")
        return held

    print("\nQuality gate ERROR - baseline envelope drift.")
    for line in stops:
        print(line)
    print(f"  {BASELINE_DRIFT_WHY}")
    if allow_drift:
        print("WARNING - --allow-baseline-drift is set, so the ratchet continues on counts that "
              "are not comparable. Refreeze the baseline.")
        return held
    print("Refreeze the baseline with --freeze-grandfather-file and review the diff, or pass "
          "--allow-baseline-drift for a single run.")
    sys.exit(2)


def lint_coverage():
    """One word for what the SQL lint arm did on this run.

    ran    - every SQL file reached sqlfluff and came back with a report.
    none   - the run found no SQL file, so there was nothing to lint.
    broken - at least one SQL file did not reach sqlfluff, so the counts under-report."""
    if SQLFLUFF_RUN_STATS["files_failed"] > 0:
        return "broken"
    if SQLFLUFF_RUN_STATS["files_seen"] == 0:
        return "none"
    return "ran"


def report_broken_lint_arm(action):
    """Print what broke and what the operator does about it."""
    stats = SQLFLUFF_RUN_STATS
    print(f"\nQuality gate ERROR - the SQL lint arm did not run, so this {action} is not measured.")
    print(f"  sql files seen {stats['files_seen']}, linted {stats['files_linted']}, "
          f"failed {stats['files_failed']}")
    print("  Each failure printed an ERROR line above with the reason from sqlfluff.")
    print("  A crashed linter reports zero SQL violations, which reads exactly like a clean "
          "repository. Fix the linter, then run this again.")


def check_freeze_lint_coverage():
    """Refuse to freeze a baseline the linter never measured.

    A baseline is a permanent record that every later run trusts without re-proving it, and
    a broken linter freezes zero SQL defects that read as a clean repository. There is no
    override, because no adoption needs a baseline it cannot prove."""
    verdict = lint_coverage()
    if verdict == "broken":
        report_broken_lint_arm("freeze")
        print("  No grandfather file was written. Nothing on disk changed.")
        sys.exit(2)
    if verdict == "none":
        print("\nWARNING - this run found no SQL file, so the baseline covers the YAML rules only.")
        print("Check the checkout and --input-dir if you expected SQL files here.")


def check_compare_lint_coverage(frozen_meta):
    """Stop a judged run that lost the SQL coverage its baseline was frozen with.

    A broken linter drops the SQL counts to zero. Every key improves, no key regresses, and
    the gate turns green on a measurement that never happened."""
    verdict = lint_coverage()
    if verdict == "broken":
        report_broken_lint_arm("comparison")
        sys.exit(2)
    frozen_linted = (frozen_meta or {}).get("sql_files_linted")
    if verdict == "none" and frozen_linted:
        print(f"\nWARNING - the baseline was frozen over {frozen_linted} linted SQL file(s), and "
              "this run found none.")
        print("That is correct only if the SQL files were deleted on purpose. Refreeze the "
              "baseline if they were.")
        return
    if verdict == "ran":
        stats = SQLFLUFF_RUN_STATS
        print(f"Ratchet: sqlfluff linted {stats['files_linted']} of {stats['files_seen']} "
              "SQL file(s), no failures.")


def grandfather_key(issue, input_dir):
    """Identity of a defect for the ratchet - the file it lives in plus the rule it broke.
    Relative to --input-dir so the key survives whatever path the build checks out to."""
    filepath = issue["primaryLocation"]["filePath"]
    try:
        rel = os.path.relpath(filepath, input_dir).replace("\\", "/")
    except ValueError:
        rel = filepath.replace("\\", "/")
    return f"{rel}::{issue['ruleId']}"


def grandfather_counts(issues, input_dir):
    """How many blocking defects exist right now for each file and rule pair."""
    counts = {}
    for issue in issues:
        key = grandfather_key(issue, input_dir)
        counts[key] = counts.get(key, 0) + 1
    return counts


def write_grandfather_file(path, counts, input_dir, total_issues):
    """Freeze the current counts to disk so they can be committed and reviewed."""
    baseline = {
        "repo": os.path.basename(os.path.abspath(input_dir)),
        "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "why": GRANDFATHER_WHY,
        "counts": counts,
        "meta": {
            "total_issues": total_issues,
            "blocking_issues": sum(counts.values()),
            "validator": "resources/quality/validate.py",
            # Proof that the counts were measured. True means every SQL file reached
            # sqlfluff. None means the run found no SQL file. False never reaches disk,
            # because check_freeze_lint_coverage stops the freeze first.
            "sqlfluff_ran": {"ran": True, "none": None, "broken": False}[lint_coverage()],
            "sql_files_seen": SQLFLUFF_RUN_STATS["files_seen"],
            "sql_files_linted": SQLFLUFF_RUN_STATS["files_linted"],
            **current_envelope(input_dir),
        },
    }
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w") as f:
        json.dump(baseline, f, indent=2)
    return baseline


def load_grandfather_file(path):
    """Load a frozen baseline whole, envelope and all. A named file that is not there is a
    broken adoption, not an empty ratchet, so stop with exit 2 rather than silently swap in
    a stricter gate."""
    if not os.path.exists(path):
        print(f"\nGrandfather file not found: {path}")
        print("That is a broken adoption, not an empty baseline. Freeze one with "
              "--freeze-grandfather-file before pointing the gate at it.")
        sys.exit(2)
    with open(path) as f:
        baseline = json.load(f)
    counts = baseline.get("counts")
    if not isinstance(counts, dict):
        print(f"\nGrandfather file {path} has no usable 'counts' object.")
        sys.exit(2)
    return baseline


def read_grandfather_file(path):
    """The counts alone, for a caller that does not need the envelope."""
    return load_grandfather_file(path)["counts"]


def main():
    parser = argparse.ArgumentParser(description="Validate Databricks YAML and SQL files")
    parser.add_argument("--input-dir", default=".", help="Root directory of the project")
    parser.add_argument("--output", default="sonar-issues.json", help="Output file for SonarQube issues")
    parser.add_argument(
        "--grandfather-file",
        default=None,
        metavar="PATH",
        help="Committed baseline of the blocking issues this repository already had. Only "
             "counts above the baseline fail the build, so inherited debt does not block and a "
             "net-new defect does. Omit the flag to keep the previous behaviour exactly."
    )
    parser.add_argument(
        "--freeze-grandfather-file",
        default=None,
        metavar="PATH",
        help="Measure the blocking issues now, write them to PATH and exit 0 without judging. "
             "Freezing the baseline is a deliberate act, never something the judged run does "
             "to itself. Commit the result and review the diff."
    )
    parser.add_argument(
        "--allow-baseline-drift",
        action="store_true",
        help="Downgrade a linter version or linter config mismatch from an error to a warning "
             "for this run. Use it to land an upgrade, then refreeze the baseline. It does not "
             "make the counts comparable, it only stops the gate from blocking on them."
    )
    parser.add_argument(
        "--overwrite-switch-base",
        help="Git ref to compare configs against. Reports configs that switch from type1 or type2 to "
             "overwrite with plain copies. Off unless jobConfigs.json sets Shared.overwrite_switch_check, "
             "so a repo that sets nothing gets the same report as before."
    )
    args = parser.parse_args()

    if args.grandfather_file and args.freeze_grandfather_file:
        parser.error(
            "--grandfather-file and --freeze-grandfather-file are mutually exclusive. A run "
            "that refreezes its own baseline can never fail."
        )

    all_issues = []

    # ── YAML Validation ──────────────────────────────────────────────────────
    yaml_files = find_yaml_files(args.input_dir)

    if yaml_files:
        print("\n── YAML Validation ──")
        for filepath in yaml_files:
            print(f"Validating: {filepath}")

            filename_issues = validate_filename(filepath)
            if filename_issues:
                for issue in filename_issues:
                    print(f"  ❌ {issue['primaryLocation']['message']}")
                all_issues.extend(filename_issues)

            issues = validate_file(filepath)
            if issues:
                for issue in issues:
                    print(f"  ❌ {issue['primaryLocation']['message']}")
                all_issues.extend(issues)
            else:
                print(f"  ✅ Passed")

    # ── SQL Validation ───────────────────────────────────────────────────────
    # Temporarily disabled pending finalisation of SQL naming and structure standards.
    # sql_files = find_sql_files(args.input_dir)

    # if sql_files:
    #     print("\n── SQL Validation ──")
    #     for filepath in sql_files:
    #         print(f"Validating: {filepath}")

    #         filename_issues = validate_sql_filename(filepath)
    #         if filename_issues:
    #             for issue in filename_issues:
    #                 print(f"  ❌ {issue['primaryLocation']['message']}")
    #             all_issues.extend(filename_issues)

    #         sqlfluff_issues = validate_sql_with_sqlfluff(filepath)
    #         if sqlfluff_issues:
    #             for issue in sqlfluff_issues:
    #                 print(f"  ❌ {issue['primaryLocation']['message']}")
    #             all_issues.extend(sqlfluff_issues)

    #         custom_issues = validate_sql_custom_rules(filepath)
    #         if custom_issues:
    #             for issue in custom_issues:
    #                 print(f"  ❌ {issue['primaryLocation']['message']}")
    #             all_issues.extend(custom_issues)

    #         structure_issues = validate_sql_query_structure(filepath)
    #         if structure_issues:
    #             for issue in structure_issues:
    #                 print(f"  ❌ {issue['primaryLocation']['message']}")
    #             all_issues.extend(structure_issues)

    #         if not filename_issues and not sqlfluff_issues and not custom_issues and not structure_issues:
    #             print(f"  ✅ Passed")

    #     # A file the linter failed on carries a BLOCKER issue into the SonarQube report.
    #     # The console counter only reaches a human who reads the log. The report is what
    #     # the pipeline gate reads, so the failure has to be an issue as well as a count.
    #     lint_failures = sqlfluff_failure_issues()
    #     if lint_failures:
    #         all_issues.extend(lint_failures)
    # else:
    #     print("No SQL files found in src/")

    # A disabled check has to say so on the console. Without this block the run prints
    # no SQL line at all, and a clean report reads as a clean repository. The count is
    # the size of the hole, so a reader sees what went unchecked.
    skipped_sql_files = find_sql_files(args.input_dir)
    print("\n── SQL Validation ──")
    print(f"  SKIPPED - SQL validation is off in this library version. "
          f"{len(skipped_sql_files)} SQL file(s) went unchecked.")
    print("  SQL naming, the sqlfluff lint, the custom rules and the query structure "
          "are NOT checked by this run.")
    print("  Re-enable the block above to check them. Owner - the platform team.")

    # ── Overwrite switch with plain copies (opt-in) ──────────────────────────
    ow_issues = []
    if args.overwrite_switch_base:
        RULES_REGISTRY.append(OVERWRITE_SWITCH_RULE)
        print(f"\n── Overwrite Switch (base {args.overwrite_switch_base}) ──")
        ow_issues, ow_armed = validate_overwrite_switch(args.input_dir, args.overwrite_switch_base)
        if not ow_armed:
            print(f"  ⚠️  base ref {args.overwrite_switch_base} not in this checkout - overwrite switch NOT checked")
        for issue in ow_issues:
            print(f"  ❌ {issue['primaryLocation']['filePath']} - {issue['primaryLocation']['message']}")
        if ow_armed and not ow_issues:
            print("  ✅ Passed")
        all_issues.extend(ow_issues)

    # ── Write SonarQube Generic Issue Report ─────────────────────────────────
    sonar_report = {
        "rules": RULES_REGISTRY,
        "issues": all_issues
    }
    with open(args.output, "w") as f:
                json.dump(sonar_report, f, indent=2)

    print(f"\nValidation complete. {len(all_issues)} issue(s) found.")
    print(f"Report written to: {args.output}")

    # ── Quality Gate — fail the pipeline if any HIGH or above issues are found ──
    # BLOCKER and HIGH issues cause exit code 1 — failing the Jenkins/CI pipeline
    # LOW issues are written to sonar-issues.json but do NOT fail the pipeline
    blocking_severities = {"BLOCKER", "HIGH"}
    blocking_rules = {
        rule["id"]: max(
            (impact["severity"] for impact in rule.get("impacts", [])),
            key=lambda s: ["LOW", "MEDIUM", "HIGH", "BLOCKER"].index(s),
            default="LOW"
        )
        for rule in RULES_REGISTRY
    }

    failing_issues = [
        issue for issue in all_issues
        if blocking_rules.get(issue["ruleId"], "LOW") in blocking_severities
    ]

    # ── Ratchet — grandfather the defects that already exist ─────────────────
    # --freeze-grandfather-file writes the current counts and judges nothing.
    # --grandfather-file fails only on counts ABOVE the frozen baseline, so inherited debt
    # does not block anyone on day 1 and a net-new instance of the same defect stops the build.
    # With neither flag set, nothing below this block changes, so no repository changes
    # behaviour until it opts in.
    if args.freeze_grandfather_file:
        check_freeze_lint_coverage()
        frozen = grandfather_counts(failing_issues, args.input_dir)
        written = write_grandfather_file(
            args.freeze_grandfather_file, frozen, args.input_dir, len(all_issues)
        )
        stamped = written["meta"]["sqlfluff_version"]
        print(f"\nFroze {sum(frozen.values())} blocking issue(s) across {len(frozen)} file/rule pair(s).")
        if stamped:
            print(f"Stamped sqlfluff {stamped}, config {written['meta']['sqlfluff_config_sha256']}, "
                  f"{len(written['meta']['sqlfluff_rules_allowed'])} allowed rule(s). A later run "
                  "under another envelope will not be compared against this baseline in silence.")
        else:
            print("WARNING - sqlfluff reported no version, so meta.sqlfluff_version is null and a "
                  "later run cannot check it. Install sqlfluff and refreeze.")
        print(f"Grandfather file written to: {args.freeze_grandfather_file}")
        print("Commit it and review the diff. Do not regenerate it from a run being judged.")
        sys.exit(0)

    # An opted-in overwrite switch blocks with or without the ratchet. A switch is new by
    # definition (diff against base), and config/ is outside sonar.sources, so sonar never sees it.
    if ow_issues:
        print(f"\nQuality gate FAILED - {len(ow_issues)} config(s) switch to overwrite with plain copies.")
        sys.exit(1)

    if args.grandfather_file:
        baseline_doc = load_grandfather_file(args.grandfather_file)
        baseline = baseline_doc["counts"]
        frozen_meta = baseline_doc.get("meta") or {}
        # Two separate guards. The first asks whether this run measured the same way the
        # baseline did. The second asks whether this run measured at all.
        held_rules = report_envelope_drift(
            frozen_meta,
            current_envelope(args.input_dir),
            args.grandfather_file,
            args.allow_baseline_drift,
        )
        check_compare_lint_coverage(frozen_meta)
        current = grandfather_counts(failing_issues, args.input_dir)
        regressions = {
            k: (n, baseline.get(k, 0))
            for k, n in current.items()
            if n > baseline.get(k, 0) and k.rsplit("::", 1)[-1] not in held_rules
        }
        held_counts = {
            k: n for k, n in current.items()
            if k.rsplit("::", 1)[-1] in held_rules and n > baseline.get(k, 0)
        }
        carried = sum(min(n, baseline.get(k, 0)) for k, n in current.items())
        improved = {k: (current.get(k, 0), n) for k, n in baseline.items() if current.get(k, 0) < n}

        print(f"\nRatchet: {len(baseline)} grandfathered file/rule pair(s) from {args.grandfather_file}")
        print(f"Ratchet: {carried} blocking issue(s) carried as inherited debt, not blocking.")
        for key, (now, was) in sorted(improved.items()):
            print(f"  improved {key} {was} -> {now}. Rerun --freeze-grandfather-file to ratchet it down.")
        if held_counts:
            print(f"Ratchet: {sum(held_counts.values())} issue(s) held out of the verdict, from "
                  "rule(s) added after this baseline was frozen. Refreeze to ratchet them down.")
            for key, now in sorted(held_counts.items()):
                print(f"  held {key} 0 -> {now}")

        if regressions:
            net_new = sum(now - was for now, was in regressions.values())
            print(f"\nQuality gate FAILED - {net_new} net-new issue(s) with severity HIGH or above.")
            for key, (now, was) in sorted(regressions.items()):
                print(f"  {key}  {was} -> {now}")
            sys.exit(1)

        print("\nQuality gate PASSED - no net-new HIGH or above issues.")
        sys.exit(0)

    # No ratchet is configured, so this run reports and it does not decide. The message has to
    # say that. A line that reads FAILED above a green build teaches the reader to ignore the
    # word, and then the day the gate does block, nobody believes it.
    if failing_issues:
        print(f"\n⚠️  Quality gate NOT ARMED - {len(failing_issues)} issue(s) at severity HIGH or above.")
        print("    This build is not failed by them. The gate blocks only after this repository")
        print("    sets Shared.quality_ratchet_file in jobConfigs.json and commits a frozen")
        print("    baseline. Read resources/quality/ARMING.md before you arm it, because")
        print("    freezing the baseline is the arming action and it is not reversible by")
        print("    accident.")
        sys.exit(0)
    else:
        print(f"\n✅ Quality gate PASSED — no HIGH or above issues found.")
        sys.exit(0)


if __name__ == "__main__":
    main()
