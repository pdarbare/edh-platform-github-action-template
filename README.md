# EDH Platform GitHub Actions

This repository provides shared CI/CD actions for Databricks assets.

Application repos call a thin wrapper for their asset type. The wrapper then runs the shared build or deploy pipeline.

| Asset type | What it deploys | Build wrapper | Deploy wrapper |
|---|---|---|---|
| `databricks` | Jobs, notebooks, DLT, Liquibase schemas | `databricks-build-pipeline.yml` | `databricks-deploy-pipeline.yml` |
| `dashboard` | Databricks dashboards | `dashboard-build-pipeline.yml` | `dashboard-deploy-pipeline.yml` |
| `genie` | Databricks Genie spaces | `genie-build-pipeline.yml` | `genie-deploy-pipeline.yml` |
| `app` | Databricks Apps | `app-build-pipeline.yml` | `app-deploy-pipeline.yml` |

## Shared actions

The reusable actions live under `.github/actions/`:

- `ci-metadata`, `pr-merge-policy`, `validate-version`
- `validate-databricks-configurations`, `validate-job-configuration`, `sonar-scan`
- `framework-build`, `configure-databricks`, `dab-prepare`, `dab-local`
- `liquibase-changelog-creation`, `liquibase-run`, `publish-artifact`
- `deploy-resolve-version`, `deploy-dab`, `pipeline-summary`

Each action is defined by its `action.yml`. Application repositories call these actions from their own workflows.

## Trigger CI/CD from an application repo

An application repo needs two caller files. After that, a small YAML change, commit, and push starts the pipeline.

Replace `<asset>` with `databricks`, `dashboard`, `genie`, or `app`. Call the matching wrapper, not `dbx-build-pipeline.yml` or `dbx-deploy-pipeline.yml`.

### 1. Add the build caller

Create `.github/workflows/<asset>-build.yml` in the application repo. This example is for a Databricks job:

```yaml
name: Build

on:
  push:
    branches: [feature/**, bugfix/**, hotfix/**, develop, release/**, main]
  pull_request:
    branches: [develop, release/**, main]
  workflow_dispatch:
    inputs:
      DESTROY_DAB:
        description: Destroy the local DAB of this branch
        required: false
        default: false
        type: boolean

jobs:
  build:
    uses: pdarbare/edh-platform-github-action-template/.github/workflows/databricks-build-pipeline.yml@refactor/unified-dbx-cicd
    with:
      runner: org-arc-runner-set
      destroy_dab: ${{ inputs.DESTROY_DAB || false }}
      target_env: dev
      caller_event_name: ${{ github.event_name }}
    secrets: inherit
```

### 2. Add the deploy caller

Create `.github/workflows/<asset>-deploy-pipeline.yml` in the application repo. Keep this filename so chained deploys can start it. This example is for a Databricks job:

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
      liquibase_action:
        required: false
        default: deploy
        type: string
      liquibase_release_type:
        required: false
        default: CURRENT_RELEASE
        type: string

jobs:
  deploy:
    uses: pdarbare/edh-platform-github-action-template/.github/workflows/databricks-deploy-pipeline.yml@refactor/unified-dbx-cicd
    with:
      runner: ${{ inputs.runner }}
      app_source: ${{ inputs.app_source }}
      target_env: ${{ inputs.target_env }}
      chain_env: ${{ inputs.chain_env }}
      dry_run: ${{ inputs.dry_run }}
      debug_mode: ${{ inputs.debug_mode }}
      dab_force_deploy: ${{ inputs.dab_force_deploy }}
      liquibase_action: ${{ inputs.liquibase_action }}
      liquibase_release_type: ${{ inputs.liquibase_release_type }}
    secrets: inherit
```

### 3. Example: change one job YAML line, then deploy

This example uses a Databricks job. The same commit-and-push flow works for dashboard, genie, and app bundles.

1. Create a feature branch:

```bash
git checkout develop
git pull
git checkout -b feature/update-hello-job
```

2. Open the job YAML, for example `resources/hello_job.yml`, and change one value:

```yaml
resources:
  jobs:
    hello_job:
      name: hello_job_v2
      tasks:
        - task_key: hello
          notebook_task:
            notebook_path: ../src/hello.py
```

The only change is `name: hello_job` to `name: hello_job_v2`.

3. Commit and push:

```bash
git add resources/hello_job.yml
git commit -m "Rename hello job to hello_job_v2"
git push -u origin feature/update-hello-job
```

4. GitHub starts **Build** automatically. On a `feature/*` branch that run:

- validates the bundle
- runs SonarQube
- deploys the local job to DEV

5. Check the result:

- GitHub: application repo → **Actions** → **Build**
- SonarQube: open the project for this repo and confirm the latest analysis
- Databricks: open **Workflows** and confirm the job name is `hello_job_v2`

6. To publish and deploy through the normal promotion path, merge to `develop`. That build publishes the bundle and auto-deploys to DEV.

## What runs on each branch

| Branch | What happens |
|---|---|
| `feature/*`, `bugfix/*`, `hotfix/*` | Validate, scan, and deploy the local bundle |
| `develop` | Build, publish, and deploy to DEV |
| `release/*` | Build, publish, and deploy to TST and STG |
| `main` | Build, publish, and deploy to PRD after approval |

## Run it manually

1. Open the application repo on GitHub.
2. Go to **Actions**.
3. Select **Build** or **Deploy**.
4. Click **Run workflow**, choose the branch, and start the run.

DEV deploys from `develop`, TST and STG from `release/*`, and PRD from `main`.

## What the application repo needs

- `application.properties` with `APP_VERSION`
- `databricks.yml`
- `cicd/pipelines/jobConfigs.json`
- `cicd/pipelines/databricksHosts.json`
- Secrets for Databricks, SonarQube, and the S3 artifact role
- GitHub environments `dev`, `tst`, `stg`, `prd`, and `prd-approver`

## More detail

- [Triggering GitHub Actions](docs/triggering-github-actions.md)
- [Versioning and tagging](docs/versioning-and-tagging.md)
