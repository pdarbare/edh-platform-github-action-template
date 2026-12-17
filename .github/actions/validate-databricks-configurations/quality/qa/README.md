# the config contract and deploy order gate

this gate reads the repository working copy and stops a build when a change adds a new
instance of a defect that has already caused a production incident. it makes no databricks
call, needs no warehouse and no token.

measured on 2026-08-07. the rules take 0.5s on 84 configs and 1.7s on 448. the whole gate on a
cold agent takes 5s and 31s, and the difference is `acct_dab_inventory.py`, which reads the
bundle once per build.

## what it blocks, and why each rule exists

the rules are derived from 62 production job incidents. 26 of the 62, 42%, fall into 2
clusters that a static read of the repository can catch before a merge.

| check | severity | what fails the build |
|---|---|---|
| `c2_r1_key_declared` | BLOCK | a merge, type1, type2, overwrite or reprocess load declares no `primary_key`. the load cannot tell a new row from a changed one |
| `c2_r2_append_with_key` | BLOCK | an append load declares a `primary_key` but no dedupe, so a replay writes the same business row twice |
| `c2_r3_overwrite_identity_key` | BLOCK | an overwrite load keys on a generated identity column with no business key. the identity is new every run, so it hides a duplicate instead of stopping one |
| `c2_r4_config_columns_in_ddl` | BLOCK | the config writes a column the target DDL does not create, or leaves a NOT NULL column unfilled |
| `c2_r5_producer_contract` | BLOCK | the config reads a column that the producing view or table does not output |
| `c2_r6_framework_view_reentrant` | WARN | a framework view is not safe to rebuild in place |
| `c2_r7_utc_read_uses_pacific` | BLOCK | a registered UTC column is compared or cast to a date without `from_utc_timestamp(col, 'America/Los_Angeles')`, so rows land in the wrong day |
| `c2_r7_tz_register_resolves` | BLOCK | the timezone column register has no owner, so rule 7 covers only what is seeded |
| `c3_source_has_producer` | BLOCK | a config reads an object that no task in this bundle creates and no catalogue holds |
| `c3_producer_edge_declared` | BLOCK | a load task reads an object this bundle creates, and declares no dependency on the task that creates it |
| `c3_scheduled_load_reads_manual` | BLOCK | a scheduled load reads an object whose only producer carries no schedule and no edge from the load. the load fails with TABLE_OR_VIEW_NOT_FOUND on the first run after a fresh deploy |
| `c2_r9_failure_strategy_known` | BLOCK | a config declares a data quality `failure_strategy` the framework does not hold. the provider raises before it reads any asset, so the task dies with `UnboundLocalError` and names neither the file nor the key |
| `c3_ddl_create_before_touch` | BLOCK | inside 1 sql folder, the file that alters an object runs before the file that creates it. the runner raises on the first failed statement, so every later file is skipped |
| `c3_job_registered_in_tags` | BLOCK | a job a resource file declares is absent from `tags.yml`, or carries no `JobOwner` or no `CriticalStatus`. the job has no named owner when it fails at 03:00 |
| `c3_job_registered_in_notify` | BLOCK | a job a resource file declares is absent from the prd target of `notification.yml`, or declares no `webhook_notifications`. a production failure sends no alert |

## the 3 rules added on 2026-08-08, and why they are here

all 3 come from the same shape. **the platform enforces the rule LATE - at build time, at run
time, or by the order of a folder - so no offline check could see it.** each rule is a COPY of
a rule the platform already enforces. not one of them invents a rule.

| rule | the platform file it copies | proven to fail on |
| --- | --- | --- |
| `c2_r9_failure_strategy_known` | `FAIL_STRATEGY_MAP` in `data_quality/providers/adoc/adoc_provider.py` lines 14 to 18, and the 3 constants in `data_quality/interfaces/data_quality_provider.py` lines 7 to 9 | `edh-enterprise-manufacturing-deng` at commit `f85f9aaf`. 4 declarations of `"FAIL"` across 2 configs |
| `c3_ddl_create_before_touch` | `get_sorted_sql_files` in `src/notebooks/generic_sql_runner.ipynb` | `edh-enterprise-procurement-deng` at commit `7a8ea84`. `20_corp_procurement_tables_tagging.sql` alters a table `21_req_contract_action.sql` creates |
| `c3_job_registered_in_tags` and `c3_job_registered_in_notify` | `validateJobConfiguration` in `src/com/qualcomm/soait/jenkins/pipeline/DatabricksPipeline.groovy` line 1610 | the current tree of `edh-enterprise-insights-deng`. 4 jobs in `resources/platinum/insights.yml` are in neither file |

the first 2 rules report clean on the current tree of both repositories, because both defects
are fixed. a rule proved only green has not been tested, so each was run against the pre-fix
commit above and named the exact file.

### why the job registration rule is copied and not left to the build

the platform already runs this check. 2 facts measured on 2026-08-08 make it too late to help.

1. the stage carries `when { expression { !env.CHANGE_ID } }`, so it never runs on a pull
   request. it fires only after the merge lands on `develop`.
2. 35 of the 78 repositories that hold a `resources` folder never call it at all. 33 carry
   their own inline `cicd/pipelines/Jenkinsfile` and 2 carry no `Jenkinsfile`. only 43 use
   `databricksBuildPipeline`.

the copy carries 2 deliberate differences from its source. both are recorded in the docstring
of `declared_jobs` in `qa_c3.py`, because a copy that changes its source has to say so.

| difference | the evidence |
| --- | --- |
| the copy reads EVERY job in a resource file. the platform loop stops at the first | 44 resource files across the 4 cloned github organisations declare more than 1 job, and 177 jobs are never read. the platform error message is worded in the plural and its own `tags.yml` loop reads every job, so reading 1 is a defect in the source, not the rule |
| the copy pins the indent of the first job key. the platform matches any key at any depth | `resources/sfqct_scm/sales_cancel_pushout.yml` of `edh-enterprise-federated-deng` writes the key as `fed_scm_sales_cancel_pushout_ddl :` with a trailing space. the platform regex misses it and reads the first nested key, `schedule`, as the job name. the copy reads the real name, sees the `_ddl` suffix, and correctly exempts it |

measured on the current trees, the rule reports 4 faults in `edh-enterprise-insights-deng`,
45 in `edh-enterprise-order-management-deng`, and 0 in `edh-enterprise-federated-deng`,
`edh-enterprise-procurement-deng` and `edh-enterprise-manufacturing-deng`.

`edh-enterprise-order-management-deng` is the case the ratchet exists for. it is an inline
pipeline repository, so the platform check has never run on it, and its `tags.yml` holds 1 job
while the bundle declares 46. it carries no `notification.yml` at all. freezing the baseline
records the 45 as inherited debt and blocks only the 46th.

### known limits, with an owner

- `c3_ddl_create_before_touch`. the runner holds a second ordering, `get_ordered_sql_files`,
  which parses the leading numeric prefix instead of concatenating every digit. it runs only
  when the `ledger_enabled` widget is true, and that widget defaults to false. the rule copies
  the default ordering. a folder that is correct under the default and wrong under the ledger
  ordering is not blocked. owner - harsh kumar, to revisit when the ledger becomes the
  default.
- the job registration rules apply only when `resources/tags.yml` is present. a repository
  without that file has not adopted the tag contract, and the platform gate would fail on the
  missing file rather than on a job, so the rule reports SKIP and says why. 34 of 78
  repositories are in that shape. owner - harsh kumar, to raise the adoption question with
  release engineering by 2026-09-01.
- the first job blind spot is still live in `validateJobConfiguration` itself. this change does
  not touch the groovy loop, because fixing it there would newly fail 23 jobs in 3 repositories
  with no warning and no pre-merge signal. the pre-merge rule lands first, the teams close the
  gaps, then the groovy loop is corrected. owner - harsh kumar, to raise against the
  library by 2026-09-01.

a check that cannot resolve its input FAILS. it never passes. that rule is not negotiable -
135 certification passes were once unearned because a check reported PASS on evidence it had
never read.

## adopt

add 1 file to the repository under test.

```yaml
# tests/qa/qa_gate.yml
gate:
  repo: edh-enterprise-order-management-deng
  target: dev
  enforcement: block
  baseline: tests/qa/qa_baseline.json
```

then freeze the ratchet once, and commit it.

```
python3 qa_config_gate.py --input-dir . --freeze
```

`validate.py` in the same stage calls its ratchet a grandfather file. 1 word for 1 idea, so
`--grandfather-file` and `--freeze-grandfather-file` are accepted here too and they name the
same file. the 2 baselines are still separate files, and folding them into 1 is an open item.

the baseline records the failure count per check that already existed on the day the
repository adopted. the gate fails on a count ABOVE that number, so inherited debt does not
block every change while a new instance of the same defect does. never regenerate the
baseline from the run being judged.

a repository with no `tests/qa/qa_gate.yml` has not adopted. the gate exits 0 and says so.

## adopt from an inline jenkinsfile

`databricksBuildPipeline` runs this gate for you. a repository that carries its own inline
`cicd/pipelines/Jenkinsfile` does not use that pipeline, so it needs 1 more step. 34 of the
100 EDH deng repositories are in that shape.

```groovy
stage('Config Gate') {
    steps {
        script { qaConfigGate() }
    }
}
```

`qaConfigGate` extracts the same 8 files and runs the same command. it builds its own virtual
environment, so it does not depend on the `validate.py` stage running first. pass
`qaConfigGate(venv: 'tmp_exec/quality/venv')` to reuse an existing one.

## exit codes

| code | meaning |
|---|---|
| 0 | clean, within the baseline, or not adopted |
| 1 | a blocking check regressed above its baseline |
| 2 | the gate could not run. a missing baseline, an empty bundle inventory, or a layer that asserted 0 things |

exit 2 is never reported as clean. green because nothing ran is the worst verdict a gate can
give, and it is the state a gate decays into silently.

## the test that proves the rules

```
python3 qa_c2_c3_selftest.py
```

49 cases. every rule is proved twice - 1 built repository holds the defect and the rule must
FAIL, 1 holds the correct form and the same rule must PASS or read not applicable. a rule
that only ever fails is a constant, not a rule.

the fixture is a real repository on disk, not a mock. each case writes `databricks.yml`,
`resources/*.yml`, `config/silver/*.json` and `src/sql/*.sql`, builds the bundle inventory,
and calls the same `audit()` the gate calls. no business data is used, every value is
invented for the test.

`.github/workflows/qa-gate-selftest.yml` runs it on every pull request that touches this
folder, so a rule cannot be weakened without the check going red.

## run it by hand

```
pip install -r requirements.txt
python3 qa_config_gate.py --input-dir /path/to/repo
python3 qa_config_gate.py --input-dir /path/to/repo --strict   # ignore the baseline
```

## what is here

| file | what it is |
|---|---|
| `qa_config_gate.py` | the entry point. adoption, the ratchet, the exit code |
| `qa_c2.py` | the 9 config contract rules |
| `qa_c3.py` | the producer and consumer graph, deploy order, and job registration |
| `qa_layer0.py` | the config reader and the 5 rung name ladder both rule sets call |
| `qa_repo.py` | the repository profile. 1 place for a repository specific fact |
| `acct_dab_inventory.py` | resolves every asset the bundle deploys, with every `${var.*}` substituted from the deploy target |
| `tz_utc_pacific_register.json` | the column register rule 7 reads |

## what this gate does NOT do

- it does not read data. no row, no count, no sample leaves the workspace, because it never
  opens a connection.
- it does not check a transform. that is a separate layer and it needs pyspark.
- it does not check whether a source object exists in the catalogue. `qa_c3.py --preflight`
  does, it needs a warehouse, and it is a post deploy command, not a pre merge one.
- `qa_repo.py` carries workspace defaults for the wider harness. the gate reads none of them.
