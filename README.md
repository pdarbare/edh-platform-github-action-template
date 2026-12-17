# EDH Platform GitHub Actions Shared Library

This repository is the shared GitHub Actions CI/CD library for Databricks assets.

Application repositories keep only thin caller workflows. Those callers start the shared build or deploy pipeline in this repository and pass `asset_type`.

## Databricks assets

| Asset type | What it deploys | `asset_type` |
|---|---|---|
| `databricks` | Jobs, notebooks, DLT, Liquibase schemas | `databricks` |
| `dashboard` | Databricks dashboards | `dashboard` |
| `genie` | Databricks Genie spaces | `genie` |
| `app` | Databricks Apps | `app` |

All four assets use Databricks Asset Bundles (`databricks.yml`). They share the same versioning, SonarQube, S3 artifact, and environment promotion rules.

Asset-specific extras:

- **databricks**: Liquibase, optional framework build, job/notification validation, SNAPSHOT deploy to DEV
- **app**: start/stop the Databricks App after bundle deploy/destroy
- **dashboard** and **genie**: common DAB path only

## How the pipelines are structured

```text
Application repo caller
        |
        v
dbx-build-pipeline.yml   -> dbx-deploy-pipeline.yml
```

Shared workflows:

- [`.github/workflows/dbx-build-pipeline.yml`](.github/workflows/dbx-build-pipeline.yml)
- [`.github/workflows/dbx-deploy-pipeline.yml`](.github/workflows/dbx-deploy-pipeline.yml)

Reusable actions under `.github/actions/`:

- `ci-metadata`, `pr-merge-policy`, `validate-version`
- `validate-databricks-configurations`, `validate-job-configuration`, `sonar-scan`
- `framework-build`, `configure-databricks`, `dab-prepare`, `dab-local`
- `liquibase-changelog-creation`, `liquibase-run`, `publish-artifact`
- `deploy-resolve-version`, `deploy-dab`, `pipeline-summary`

On this refactor branch those actions are loaded from `pdarbare/edh-platform-github-action-template` at `refactor/unified-dbx-cicd`.

### Build step order

1. Metadata and branch policy
2. Version check
3. Config validation and SonarQube
4. Databricks auth and bundle prepare
5. Local deploy or destroy
6. Liquibase, only for `asset_type=databricks`
7. Publish and tag
8. Summary
9. Auto-deploy jobs for DEV, TST, STG, PRD

### Deploy step order

1. Resolve version and run checks 1 to 3
2. Auth
3. Checkout tag and retrieve the published bundle
4. Liquibase plan or apply, only for `asset_type=databricks`
5. Validate or deploy
6. PRD approval gate
7. Summary and optional chain deploy

Call `dbx-build-pipeline.yml` and `dbx-deploy-pipeline.yml` from application repos. Pass `asset_type` as `databricks`, `dashboard`, `genie`, or `app`.

A sample bundle for local and personal GitHub testing lives in [`examples/e2e-sample`](examples/e2e-sample). Use the **E2E Sample Deploy** and **E2E Sample Sonar** workflows on this repository. Do not create a second GitHub repo for that sample.

## Trigger CI/CD from an application repo

Create two caller files in the application repository.

Replace `<asset>` with `databricks`, `dashboard`, `genie`, or `app`.

### 1. Build caller -- `.github/workflows/dbx-build.yml`

```yaml
name: Build

on:
  push:
    branches:
      - feature/**
      - bugfix/**
      - hotfix/**
      - develop
      - release/**
      - main
  pull_request:
    branches:
      - develop
      - release/**
      - main
  workflow_dispatch:
    inputs:
      DESTROY_DAB:
        description: Destroy the local DAB of this branch
        required: false
        default: false
        type: boolean

jobs:
  build:
    uses: pdarbare/edh-platform-github-action-template/.github/workflows/dbx-build-pipeline.yml@refactor/unified-dbx-cicd
    with:
      asset_type: <asset>
      runner: org-arc-runner-set
      destroy_dab: ${{ inputs.DESTROY_DAB || false }}
      target_env: dev
      caller_event_name: ${{ github.event_name }}
    secrets: inherit
```

Example for a dashboard repo:

```yaml
with:
  asset_type: dashboard
```

### 2. Deploy caller -- `.github/workflows/dbx-deploy-pipeline.yml`

The deploy caller filename must be `dbx-deploy-pipeline.yml`. Chain deploys dispatch this file in the application repo.

```yaml
name: Deploy

on:
  workflow_dispatch:
    inputs:
      runner:
        required: false
        default: org-arc-runner-set
        type: string
      app_source:
        required: false
        default: ''
        type: string
      target_env:
        required: true
        default: dev
        type: choice
        options: [dev, tst, stg, prd, sbx]
      chain_env:
        required: false
        default: NONE
        type: string
      dry_run:
        required: false
        default: 'false'
        type: choice
        options: ['false', 'true']
      debug_mode:
        required: false
        default: 'false'
        type: choice
        options: ['false', 'true']
      dab_force_deploy:
        required: false
        default: 'false'
        type: choice
        options: ['false', 'true']

jobs:
  deploy:
    uses: pdarbare/edh-platform-github-action-template/.github/workflows/dbx-deploy-pipeline.yml@refactor/unified-dbx-cicd
    with:
      asset_type: <asset>
      runner: ${{ inputs.runner }}
      app_source: ${{ inputs.app_source }}
      target_env: ${{ inputs.target_env }}
      chain_env: ${{ inputs.chain_env }}
      dry_run: ${{ inputs.dry_run }}
      debug_mode: ${{ inputs.debug_mode }}
      dab_force_deploy: ${{ inputs.dab_force_deploy }}
    secrets: inherit
```

For a **databricks** repo, also pass the Liquibase inputs on the deploy caller:

```yaml
      liquibase_action:
        required: false
        default: deploy
        type: string
      liquibase_release_type:
        required: false
        default: CURRENT_RELEASE
        type: string
```

and in `with:`:

```yaml
      liquibase_action: ${{ inputs.liquibase_action }}
      liquibase_release_type: ${{ inputs.liquibase_release_type }}
```

## What runs on each branch

| Branch | Build | Auto deploy |
|---|---|---|
| `feature/*`, `bugfix/*`, `hotfix/*` | Validate, SonarQube, local DAB deploy | No |
| `develop` | Build, publish, tag `-rc.N` | DEV |
| `release/*` | Build, publish, tag `-rc.N` | TST, and STG unless `stg_chain_deploy=no` |
| `main` | Build, publish, tag `X.Y.Z` or `X.Y.Z-fix.N` | PRD, after approval |

Databricks assets also auto-deploy a SNAPSHOT build from `develop` to DEV.

## Manual trigger

1. Open the application repository on GitHub.
2. Go to **Actions**.
3. Select the build or deploy caller workflow.
4. Click **Run workflow**, choose the branch, fill inputs, and start the run.

Build inputs for dashboard, genie, and app:

| Input | Default | Meaning |
|---|---|---|
| `runner` | `org-arc-runner-set` | Runner set |
| `target_env` | `dev` | `dev`, `tst`, `stg`, `prd`, `sbx` |
| `destroy_dab` | `false` | Destroy the local DAB and skip the other steps |
| `sonar_only` | `false` | Run only the SonarQube scan |

Databricks build also accepts Liquibase inputs. See [docs/triggering-github-actions.md](docs/triggering-github-actions.md).

Deploy inputs:

| Input | Default | Meaning |
|---|---|---|
| `target_env` | required | Target environment |
| `app_source` | empty | Version to deploy. Empty reads `application.properties` |
| `chain_env` | `NONE` | Next environment after success |
| `dry_run` | `false` | Plan only |
| `debug_mode` | `false` | Verbose Databricks CLI logs |
| `dab_force_deploy` | `false` | Force bundle deploy |

DEV must be triggered from `develop`, TST/STG from `release/*`, and PRD from `main`.

## Application repo requirements

The application repo must provide:

- `application.properties` with `APP_VERSION`
- `databricks.yml`
- `cicd/pipelines/jobConfigs.json` with `Shared.domain` and `Shared.workflow`
- `cicd/pipelines/databricksHosts.json`
- Databricks repos also need Liquibase config under `cicd/pipelines/`

Required access:

- Runner set `org-arc-runner-set`
- Secrets `EDH_DBXWF_<DOMAIN>_<ENV>_CLIENT_ID` and `EDH_DBXWF_<DOMAIN>_<ENV>_CLIENT_SECRET`
- Secret `EDH_SONAR_TOKEN`
- Secret `EDH_ARTIFACT_AWS_DENG_ROLE_ARN`
- GitHub environments `dev`, `tst`, `stg`, `prd`, `sbx`
- GitHub environment `prd-approver` for production approval

## Versioning

On this refactor branch, application repos should call `pdarbare/edh-platform-github-action-template` at `refactor/unified-dbx-cicd`. After a release is published they can pin `@main` or an immutable tag.

See [docs/versioning-and-tagging.md](docs/versioning-and-tagging.md) and [docs/triggering-github-actions.md](docs/triggering-github-actions.md).
