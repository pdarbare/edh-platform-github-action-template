# Databricks Configuration Quality Rules

## Overview
Quality rules for Databricks resource YAML files are enforced **as code** in this repository.
No manual rule configuration in SonarQube is required. Rules are version-controlled, reviewed like any other code change, and reported through the SonarQube Quality Gate.

## How It Works
```
SCM Post Checkout
  ├── Databricks CLI install
  └── pip install requirements
          ↓
Job Configuration Validation (main branch only)
          ↓
Validate Databricks Configurations
  └── Validates YAML against JSON Schema
  └── Validates SQL via sqlfluff + custom rules
  └── Outputs sonar-issues.json
          ↓
SonarQube Scan
  └── SonarQube scanner picks up the report
          ↓
Quality Gate enforces pass/fail
```

## Folder Structure
```
cicd/
├── exec/install/
│   └── setup.sh                       ← installs Databricks CLI, pip deps
└── quality/
    ├── .sqlfluff                      ← sqlfluff config (dialect, rules)
    ├── README.md                      ← this file
    ├── requirements.txt               ← Python dependencies (pyyaml, jsonschema, sqlfluff)
    ├── validate.py                    ← validation script (YAML + SQL)
    └── schemas/
        ├── databricks-job-schema.json     ← rules for resources.jobs
        └── databricks-pipeline-schema.json← rules for resources.pipelines
```

---

## Required Fields

### Jobs (`resources.jobs`)
| Field | Required | Description |
|---|---|---|
| `name` | ✅ | Job display name — must follow naming convention |
| `tasks` | ✅ | At least one task must be defined |
| `tasks[].task_key` | ✅ | Every task must have a unique key |
| `tags` | ⚪ Optional | If present, content is not validated — managed by pipeline |

### DLT Pipelines (`resources.pipelines`)
| Field | Required | Description |
|---|---|---|
| `name` | ✅ | Pipeline display name — must follow naming convention |
| `target` | ✅ | Target schema for pipeline output |
| `catalog` | ✅ | Unity Catalog name |
| `libraries` | ✅ | At least one notebook or file reference |
| `tags` | ⚪ Optional | If present, content is not validated — managed by pipeline |

> **Note:** `permissions` are managed centrally by Qualcomm and are not required in the YAML definitions.

> **Note:** `notifications` and `tags` are managed separately via `tags.yml` and `notification.yml` in the pipeline — not enforced here.

---

## Naming Conventions

All Databricks resource identifiers must follow these rules:
- ✅ Lowercase letters only
- ✅ Words separated by underscores
- ✅ No spaces or special characters
- ✅ Must start with a letter

| Identifier | Pattern | Example |
|---|---|---|
| Job `name` | `^[a-z][a-z0-9_]*$` | `job_data_deng_accounting_coa_business_line` |
| Task `task_key` | `^[a-z][a-z0-9_]*$` | `task_load_business_line_silver_type2` |
| Pipeline `name` | `^[a-z][a-z0-9_]*$` | `enterprise_platform_sonar_dlt_pipeline` |
| File names (in `resources/`) | `^[a-z][a-z0-9_]*\.ya?ml$` | `coa_load_05_business_line.yml` |

---

## Running Locally
```bash
# Install Python dependencies
pip install pyyaml jsonschema sqlfluff

# Run YAML + SQL validation
python3 cicd/quality/validate.py --input-dir . --output sonar-issues.json
```

---

## Adding or Updating Rules

### YAML Rules
1. Update the relevant schema file in `schemas/`
2. Add a plain-English `errorMessage` for every new rule
3. Update this README to reflect the change
4. Raise a PR — rules are reviewed like any other code change

### SQL Rules
1. **sqlfluff rules** — update `.sqlfluff` to add/remove rule codes
2. **Custom rules** — update `validate_sql_custom_rules()` in `validate.py`
3. Update this README to reflect the change
4. Raise a PR

---

## SonarQube Quality Profiles Setup

The following quality profiles must be assigned to the project in SonarQube before the pipeline Quality Gate will enforce rules correctly.

### Quality Profiles

| Language | Profile Name |
|---|---|
| YAML | `platform-databricks-cicd-yaml` |
| Python | `platform-databricks-cicd-python` |

### Steps to Assign Profiles to the Project

1. Log in to SonarQube at `https://<your-sonarqube-host>`
2. Navigate to **Projects** and open **`edh-enterprise-platform-sonar-deng`**
3. Go to **Project Settings** → **Quality Profiles**
4. For each language, click the dropdown and select the profile:
   - **YAML** → select `platform-databricks-cicd-yaml`
   - **Python** → select `platform-databricks-cicd-python`
5. Click **Save**

### Steps to Create a Profile (if it does not exist)

1. Go to **Quality Profiles** in the top navigation
2. Click **Create** (top right)
3. Fill in:
   - **Name**: `platform-databricks-cicd-python` (or `platform-databricks-cicd-yaml`)
   - **Language**: `Python` (or `YAML`)
   - **Parent**: `Sonar way` — inherits baseline rules
4. Click **Create**
5. Open the new profile → click **Activate More Rules**
6. Activate the rules listed in the **Active Quality Rules** section below
7. Repeat for the other language

---

## Active Quality Rules

### Python / PySpark Rules (18 Rules)

#### 🔴 Security Rules (Blocker)

| # | Rule Name | Severity | Category | Tags |
|---|-----------|----------|----------|------|
| 1 | Credentials should not be hard-coded | Blocker | Security | CWE, Responsibility |
| 2 | Database queries should not be vulnerable to injection attacks | Blocker | Security | CWE, SQL, Intentionality |
| 3 | JWT secrets should not be disclosed | Blocker | Security | CWE, Responsibility |
| 4 | Long-term AWS access keys should not be used directly in code | Blocker | Security | AWS, Responsibility |
| 5 | NoSQL operations should not be vulnerable to injection attacks | Blocker | Security | CWE, Intentionality |
| 6 | Templates and strings should not be concatenated directly | Blocker | Reliability | python314, Intentionality |

#### 🟠 Security Rules (High/Critical)

| # | Rule Name | Severity | Category | Tags |
|---|-----------|----------|----------|------|
| 7 | Formatting SQL queries is security-sensitive | High | Security | CWE, bad-practice |
| 8 | Passwords should not be stored in plaintext or with fast hashing algorithms | High | Security | CWE, Spring, Responsibility |

#### 🟡 Maintainability & Complexity Rules

| # | Rule Name | Severity | Category | Tags |
|---|-----------|----------|----------|------|
| 9 | Cognitive Complexity of functions should not be too high | High | Maintainability | brain-overload, Adaptability |
| 10 | Control flow statements should not be nested too deeply | High | Maintainability | brain-overload, Adaptability |
| 11 | PySpark Window functions should always specify a frame | High | Maintainability | PySpark, data-science, Consistency |

#### 🟢 PySpark Best Practices

| # | Rule Name | Severity | Category | Tags |
|---|-----------|----------|----------|------|
| 12 | withColumns method should be preferred over withColumn when multiple columns are specified | Medium | Reliability/Maintainability | PySpark, data-science, Intentional |
| 13 | Complex logic in withColumn, filter and when methods should be refactored | Medium/Low | Reliability/Maintainability | PySpark, data-science, Adaptability |
| 14 | PySpark DataFrames used multiple times should be cached or persisted | Medium | Maintainability | PySpark, data-science, Intentionality |
| 15 | PySpark lit(None) should be used when populating empty columns | Medium | Reliability | PySpark, data-science, Consistency |
| 16 | PySpark Pandas DataFrame columns should not use a reserved name | Medium | Reliability | PySpark, data-science, Consistency |
| 17 | The how parameter should be specified when joining two PySpark DataFrames | Medium | Reliability | PySpark, Consistency |
| 18 | The subset argument should be provided when using dropDuplicates method | Medium | Reliability/Maintainability | PySpark, data-science, Consistency |

---

### YAML Rules (20 Rules)

#### 📐 Indentation & Structure

| # | Rule Name | Severity | Focus |
|---|-----------|----------|-------|
| 1 | YAML sequences should be indented consistently | Low | List alignment |
| 2 | Indentation for mappings should be consistent | Medium | Nested structures |
| 3 | Sequences and mappings indentation should be consistent | Medium | Mixed structures |
| 4 | Too many indentation levels should be avoided | Medium | Complexity |

#### 🔤 Spacing & Formatting

| # | Rule Name | Severity | Focus |
|---|-----------|----------|-------|
| 5 | Multiple spaces inside braces should be avoided | Low | Consistency |
| 6 | Too many spaces inside brackets should be avoided | Low | Consistency |
| 7 | Multiple spaces should not appear after commas | Low | Consistency |
| 8 | Too many spaces should not be used before or after colons | Low | Consistency |
| 9 | Trailing spaces should be avoided | Low | Cleanliness |

#### 📄 Empty Lines & Layout

| # | Rule Name | Severity | Focus |
|---|-----------|----------|-------|
| 10 | Empty lines should be limited | Low | Readability |
| 11 | Multiple consecutive empty lines should be avoided | Low | Cleanliness |
| 12 | Documents should not end with empty lines | Medium | Consistency |
| 13 | Documents should not contain extra empty lines | Low | Cleanliness |

#### 📏 Line Length & Readability

| # | Rule Name | Severity | Focus |
|---|-----------|----------|-------|
| 14 | Line length should be limited | Low | Readability |
| 15 | Lines should not exceed the maximum authorized length | Medium | Readability |

#### 📝 Document Markers & Comments

| # | Rule Name | Severity | Focus |
|---|-----------|----------|-------|
| 16 | YAML documents should start with --- | Medium | Standards |
| 17 | Documents should end with a newline | Low | Standards |
| 18 | Comments should be indented consistently | Low | Readability |
| 19 | Comments should not be misaligned | Low | Readability |
| 20 | Comments should be placed correctly relative to content | Low | Readability |

#### 🔑 Naming & Syntax

| # | Rule Name | Severity | Focus |
|---|-----------|----------|-------|
| 21 | Keys should be consistently named | Low | Consistency |
| 22 | Implicit keys should be avoided when possible | Medium | Clarity |
| 23 | Invalid YAML syntax should not be used | Medium | Correctness |

---

### SQL Rules (7 Rules)

#### 🔴 Security & Correctness

| # | Rule ID | Rule Name | Severity | Enforced By |
|---|---------|-----------|----------|-------------|
| 1 | `databricks:sql-missing-catalog-prefix` | Table reference missing `enterprise_{env}` catalog prefix | HIGH | Custom regex |

#### 🟠 Anti-Patterns

| # | Rule ID | Rule Name | Severity | Enforced By |
|---|---------|-----------|----------|-------------|
| 2 | `databricks:sql-l036` | `SELECT *` should not be used | HIGH | sqlfluff L036 |

#### 🟡 Style & Formatting

| # | Rule ID | Rule Name | Severity | Enforced By |
|---|---------|-----------|----------|-------------|
| 3 | `databricks:sql-l010` | SQL keywords must be uppercase (`and` → `AND`) | HIGH | sqlfluff L010 |
| 4 | `databricks:sql-l005` | Indentation must be consistent | LOW | sqlfluff L005 |
| 5 | `databricks:sql-l001` | Trailing whitespace should be removed | LOW | sqlfluff L001 |
| 6 | `databricks:sql-l006` | Extra blank lines should be avoided (max 1) | LOW | sqlfluff L006 |

#### 🟢 Naming Conventions

| # | Rule ID | Rule Name | Severity | Enforced By |
|---|---------|-----------|----------|-------------|
| 7 | `databricks:sql-naming-convention` | Identifiers must be snake_case — no uppercase mid-word (e.g. `qc_order_line_Status_name`) | HIGH | Custom regex |

> **Note:** Short lowercase aliases (`tgt`, `src`, `shist`, `scbill`) are allowed. File names must also follow snake_case convention (`onetime_update.sql`).

> **Config:** SQL rules are configured in `cicd/quality/.sqlfluff` using SparkSQL dialect with Jinja templating to handle `{env}` variables.

---

### Rule Summary

| Category | Count | Focus |
|----------|-------|-------|
| **Python Security (Blocker)** | 6 | Credentials, SQL injection, secrets |
| **Python Security (High)** | 2 | Password storage, SQL formatting |
| **Python Maintainability** | 3 | Complexity, nesting, cognitive load |
| **PySpark Best Practices** | 7 | DataFrame operations, performance |
| **YAML Formatting** | 23 | Indentation, spacing, readability |
| **SQL Style & Formatting** | 4 | Keyword casing, indentation, whitespace |
| **SQL Anti-Patterns** | 1 | SELECT * |
| **SQL Databricks-Specific** | 1 | Missing catalog prefix |
| **SQL Naming Conventions** | 1 | snake_case identifiers |
| **Total Active Rules** | **48** | Focused on Databricks patterns |

---

## Changelog
| Version | Date | Change |
|---|---|---|
| 1.0.0 | 2025 | Initial schema for DLT pipeline and Job validation |
| 1.1.0 | 2025 | Removed `notifications` enforcement — managed via `notification.yml` |
| 1.1.0 | 2025 | Removed `permissions` enforcement — managed centrally by Qualcomm |
| 1.1.0 | 2025 | Removed `clusters` enforcement — too prescriptive for job-level configs |
| 1.1.0 | 2025 | Made `tags` optional — content not validated, managed by pipeline |
| 1.1.0 | 2025 | Added naming convention validation for job names, task keys, pipeline names and file names |
| 1.2.0 | 2025 | Added SonarQube Python quality rules documentation |
| 1.3.0 | 2025 | Added active quality rules table (18 Python/PySpark + 23 YAML rules) |
| 1.4.0 | 2025 | Added SQL validation via sqlfluff and custom rules in validate.py |
| 1.5.0 | 2025 | Added SonarQube Quality Profiles setup instructions |
