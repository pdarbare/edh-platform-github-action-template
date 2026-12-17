# EDH Platform GitHub Actions Shared Library

This repository contains reusable GitHub Actions workflows for EDH Databricks application repositories.

Application repositories should keep only thin caller workflow files and call this repository using the `main` branch.

Example caller:

```yaml
jobs:
  databricks-build:
    uses: qcom-it-627/edh-platform-github-action-template/.github/workflows/databricks-build-pipeline.yml@v1
    with:
      runner: org-arc-runner-set
      destroy_dab: ${{ inputs.DESTROY_DAB || false }}
    secrets: inherit
```

## Reusable Workflows

```text
.github/workflows/databricks-build-pipeline.yml
.github/workflows/databricks-deploy-pipeline.yml
.github/workflows/delete-merged-branch.yml
.github/workflows/cleanup-old-runs.yml
```

## Versioning Strategy

Application repositories should call:

```text
@main
```

Do not force every app repo to pin to exact versions like `v1.0.0` or `v2.0.1`.

Maintain immutable release tags and update `main` only after validation:

```bash
git tag v1.0.0
git push origin v1.0.0

git tag -f stable v1.0.0
git push origin stable --force
```

Promote a later version:

```bash
git tag v2.0.1
git push origin v2.0.1

git tag -f stable v2.0.1
git push origin stable --force
```

Rollback:

```bash
git tag -f stable v1.0.0
git push origin stable --force
```

## Caller Repo Requirements

Application repos must provide triggers and permissions in their own thin caller workflows. This shared repo owns only reusable workflow implementation via `workflow_call`.

Application repos should have required secrets, environments and runner access configured for:

- `org-arc-runner-set`
- Databricks secrets
- SonarQube secrets
- GitHub environment approvals where applicable
- AWS/IRSA access where applicable

