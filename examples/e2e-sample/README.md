# End-to-end sample bundle

This folder is a small Databricks Asset Bundle used to test deploy and SonarQube from this repository.

It lives on the `refactor/unified-dbx-cicd` branch of `edh-platform-github-action-template`. It is not a separate application repository.

## Local deploy

```bash
cd examples/e2e-sample
databricks bundle validate --target dev --profile trial
databricks bundle deploy --target dev --profile trial --auto-approve
databricks bundle run edh_dbx_e2e_hello --target dev --profile trial
```

## GitHub Actions in this repo

Dispatch these workflows from the template repository:

- **E2E Sample Deploy** — validates and deploys `examples/e2e-sample`
- **E2E Sample Sonar** — scans the sample into SonarQube Cloud org `turingforce`

Required repository secrets:

- `DATABRICKS_HOST`
- `DATABRICKS_TOKEN`
- `SONAR_TOKEN`
