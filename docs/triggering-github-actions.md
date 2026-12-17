# Triggering GitHub Actions

This document explains the two ways to trigger the pipelines in this repository -- **automatically via branch push** and **manually via the GitHub Actions UI**.

The same branch and promotion rules apply to all four Databricks assets: `databricks`, `dashboard`, `genie`, and `app`. Application repos call `dbx-build-pipeline.yml` and `dbx-deploy-pipeline.yml` and pass `asset_type`. See [README.md](../README.md) for caller YAML, the remaining action list, and the build and deploy step order.

---

## 1. Automatic Trigger -- Push to Branch

Pipelines run automatically when code is pushed to a specific branch. The table below shows which pipeline fires for each branch.

| Branch | Pipeline Triggered |
|---|---|
| `feature/*` | Asset Build Pipeline |
| `bugfix/*` | Asset Build Pipeline |
| `hotfix/*` | Asset Build Pipeline |
| `develop` | Asset Build Pipeline -> auto-chains to **Deploy DEV** |
| `release/*` | Asset Build Pipeline -> auto-chains to **Deploy TST** and **Deploy STG** (parallel; set `stg_chain_deploy=no` to opt out) |
| `main` | Asset Build Pipeline -> auto-chains to **Deploy PRD** |

### How it works

The caller workflow in your application repository listens for `push` events and calls the reusable pipeline, passing `caller_event_name: ${{ github.event_name }}`.

```
Developer pushes to feature/my-feature
        |
Caller workflow fires (push event)
        |
Asset Build Pipeline runs:
  1. Metadata and branch policy
  2. Version check
  3. Config validation and SonarQube
  4. Databricks auth and bundle prepare
  5. Local deploy or destroy
  6. Liquibase, only for asset_type=databricks
  7. Publish and tag
  8. Summary
  9. Auto-deploy jobs for DEV, TST, STG, PRD
```

### Branch to Environment auto-chain

```
develop   -->  Build Pipeline  -->  Deploy DEV

                                    +--> Deploy TST  (always)
release/* -->  Build Pipeline  -----|
                                    +--> Deploy STG  (default; set stg_chain_deploy=no in jobConfigs.json to skip)
                                         (runs in parallel with TST)

main      -->  Build Pipeline  -->  Deploy PRD
```

> **Note:** TST and STG deploy in **parallel** after the build completes. STG is skipped only when `Shared.stg_chain_deploy` is explicitly set to `"no"` in `cicd/pipelines/jobConfigs.json`. If the key is absent it defaults to `"yes"`.

### `stg_chain_deploy` config flag

The STG parallel deploy is controlled by a single flag in `cicd/pipelines/jobConfigs.json`:

```json
{
  "Shared": {
    "stg_chain_deploy": "yes"
  }
}
```

| `stg_chain_deploy` value | TST deploys | STG deploys |
|---|---|---|
| `"yes"` or key absent | always | parallel with TST (default) |
| `"no"` | always | skipped (opt-out) |

---

## 2. Manual Trigger -- GitHub Actions UI (`workflow_dispatch`)

Both pipelines can be triggered manually from the GitHub Actions UI without pushing any code.

### Steps to trigger manually

```
1. Go to your repository on GitHub
2. Click the "Actions" tab
3. Select the pipeline from the left sidebar
4. Click "Run workflow" (top-right of the workflow runs table)
5. Select the branch to run from
6. Fill in the input fields
7. Click the green "Run workflow" button
```

---

## Build Pipeline -- Manual Trigger Inputs

Dashboard, genie, and app builds use `runner`, `target_env`, `destroy_dab`, and `sonar_only`. Databricks builds also accept the Liquibase inputs below.

| Input | Type | Default | Description |
|---|---|---|---|
| `runner` | string | `org-arc-runner-set` | Runner set to use |
| `target_env` | choice | `dev` | Target environment: `dev` `tst` `stg` `prd` `sbx` |
| `destroy_dab` | choice | `false` | Destroy local DAB after run |
| `sonar_only` | choice | `false` | Run SonarQube scan only -- skip all other steps |
| `liquibase_action` | choice | `deploy` | `deploy` = run pending changesets · `rollback` = undo to changeset · `releaselocks` = force-release stuck lock · `skip` = do nothing |
| `liquibase_rollback_layer` | choice | *(empty)* | Medallion layer to scope rollback to: `bronze` `txn` `silver` `gold` `platinum`. Empty = all layers |
| `liquibase_rollback_schema` | string | *(empty)* | Schema folder name to scope rollback to (e.g. `silver_demand_planning`). Empty = all schemas |
| `liquibase_rollback_changeset` | string | *(empty)* | Changeset ID to roll back to (inclusive). Example: `delete-me_silver_demand_planning_1.3_200_653_1` |

### Example -- Run SonarQube scan only

```
target_env      : dev
sonar_only      : true
liquibase_action: skip
```

### Example -- Run Liquibase deploy

```
target_env      : dev
liquibase_action: deploy
```

### Example -- Rollback a specific changeset on silver layer

```
target_env                  : dev
liquibase_action            : rollback
liquibase_rollback_layer    : silver
liquibase_rollback_schema   : silver_demand_planning
liquibase_rollback_changeset: delete-me_silver_demand_planning_1.3_200_653_1
```

---

## Deploy Pipeline -- Step Order

1. Resolve version and run checks 1 to 3
2. Auth
3. Checkout tag and retrieve the published bundle
4. Liquibase plan or apply, only for `asset_type=databricks`
5. Validate or deploy
6. PRD approval gate
7. Summary and optional chain deploy

## Deploy Pipeline -- Manual Trigger Inputs

Dashboard, genie, and app deploys use `target_env`, `app_source`, `chain_env`, `dry_run`, `debug_mode`, and `dab_force_deploy`. Databricks deploys also accept the Liquibase inputs below.

| Input | Type | Default | Description |
|---|---|---|---|
| `target_env` | choice | `dev` | Target environment: `dev` `tst` `stg` `prd` `sbx` |
| `app_source` | string | *(empty)* | Version to deploy e.g. `1.2.3`. Empty = reads from `application.properties` on the trigger branch |
| `chain_env` | string | `NONE` | Next environment to auto-deploy after success. `NONE` = stop |
| `liquibase_release_type` | choice | `CURRENT_RELEASE` | `CURRENT_RELEASE` = deploy only current major.minor · `ALL_RELEASES` = deploy all from start |
| `liquibase_action` | choice | `deploy` | `deploy` · `rollback` · `releaselocks` · `skip` = skip all Liquibase steps (the Databricks bundle is still deployed) |
| `liquibase_rollback_layer` | choice | *(empty)* | Medallion layer filter for rollback |
| `liquibase_rollback_schema` | string | *(empty)* | Schema folder name filter for rollback |
| `liquibase_rollback_changeset` | string | *(empty)* | Changeset ID to roll back to (inclusive) |
| `dry_run` | choice | `false` | Skip actual deploy/rollback -- plan only |
| `debug_mode` | choice | `false` | Enable verbose/debug logging |
| `dab_force_deploy` | choice | `false` | Force DAB re-deploy even if no changes detected |

### Example -- Deploy version 1.2.3 to DEV

```
Branch          : develop
target_env      : dev
app_source      : 1.2.3
liquibase_action: deploy
dry_run         : false
```

### Example -- Deploy version 1.2.3 to TST

```
Branch          : release/v1.2.3
target_env      : tst
app_source      : 1.2.3
liquibase_action: deploy
dry_run         : false
```

### Example -- Deploy version 1.2.3 to STG

```
Branch          : release/v1.2.3
target_env      : stg
app_source      : 1.2.3
liquibase_action: deploy
dry_run         : false
```

> **Note:** STG is auto-triggered in parallel with TST on every `release/*` push when
> `stg_chain_deploy=yes`. Use this manual example only to re-run STG independently.

### Example -- Deploy version 1.2.3 to PRD

> **Warning:** PRD deployments **must be triggered from the `main` branch**. The pipeline will
> block any other trigger branch.

```
Branch          : main
target_env      : prd
app_source      : 1.2.3
liquibase_action: deploy
dry_run         : false
```

### Example -- Dry run to preview what would be deployed to PRD

```
Branch          : main
target_env      : prd
app_source      : 1.2.3
liquibase_action: deploy
dry_run         : true
```

### Example -- Chain DEV to TST in a single trigger

```
Branch          : develop
target_env      : dev
app_source      : 1.2.3
chain_env       : tst
liquibase_action: deploy
```

### Example -- Force-release a stuck Liquibase lock on PRD

```
Branch          : main
target_env      : prd
liquibase_action: releaselocks
```

### Example -- Rollback a specific changeset on PRD

```
Branch                      : main
target_env                  : prd
liquibase_action            : rollback
liquibase_rollback_layer    : silver
liquibase_rollback_schema   : silver_demand_planning
liquibase_rollback_changeset: delete-me_silver_demand_planning_1.3_200_653_1
```

---

## Pipeline Flow Summary

```
                         PUSH TO BRANCH
                               |
          +--------------------+--------------------+--------------------+
          |                    |                    |                    |
    feature/*             develop             release/*               main
    bugfix/*                  |                    |                    |
    hotfix/*                  v                    v                    v
          |            Build Pipeline        Build Pipeline       Build Pipeline --> Deploy
          v                  |               |          |                              |
    Build Pipeline           v               v          v                             PRD
    (local only)       Deploy --> DEV  Deploy --> TST  Deploy --> STG
                                       (always)        (default; stg_chain_deploy=no to skip)
                                       |___________________________|
                                            both run in parallel


                        MANUAL TRIGGER (workflow_dispatch)
                               |
                  +------------+------------+
                  |                         |
           Asset Build Pipeline      Asset Deploy Pipeline
           (any branch)                     |
                               +-----------+-----------+-----------+
                               |           |           |           |
                              DEV         TST         STG         PRD
                           (develop)  (release/*)  (release/*)  (main)
```
