# Framework version as a bundle variable

The Databricks build and deploy pipelines read `requirements.json` to download the `edh_dbx_framework` wheel and the
generic notebooks. From framework 2.7.0 the notebooks no longer install the wheel themselves, so each job must list
the wheel as a job-level dependency, and that dependency path contains the version:

```yaml
environments:
  - environment_key: default
    spec:
      client: "1"
      dependencies:
        - ../../whl/edh_dbx_framework-${var.framework_version}-py3-none-any.whl
```

## What the pipelines do

Before the first `databricks bundle` command of a job, a step exports the version found in `requirements.json`:

```bash
VER=$(jq -r '[.[] | select(.packageName == "edh_dbx_framework") | .version][0] // empty' requirements.json)
echo "BUNDLE_VAR_framework_version=$VER" >> "$GITHUB_ENV"
```

The step is in `databricks-build-pipeline.yml` (job `ci-build`: validate, local deploy, local destroy) and in
`databricks-deploy-pipeline.yml` (jobs `prepare` and `deploy`: validate, plan, deploy).

## What an application repo does

Declare the variable once in `databricks.yml`. A default is only a fallback for local runs:

```yaml
variables:
  framework_version:
    description: "edh_dbx_framework version used by the jobs"
    default: "2.6.1"
```

A framework bump is then only a `requirements.json` change.

## Compatibility

- Repos that do not declare `framework_version` are unaffected: the CLI ignores `BUNDLE_VAR_*` values for variables the
  bundle does not declare.
- A `requirements.json` that is missing, empty, or has no `edh_dbx_framework` entry exports nothing, and the bundle keeps
  its own default.
- If `requirements.json` lists `edh_dbx_framework` more than once, the first entry is used.
- The export step never fails a job: `jq` errors are ignored, so a malformed `requirements.json` is still reported by the
  existing "Download requirements" step and not by this one.
