# Handling Databricks Bundle Deploy Lock Errors

## What is this error?

`databricks bundle deploy` locks the bundle state in the workspace while it
deploys. If a deploy stops without releasing the lock, the next deploy fails:

```text
Error: Failed to acquire deployment lock: deploy lock acquired by <user/identity> at <timestamp>.
Another deployment may be in progress. Use --force-lock to override, but this may
conflict with the other deployment if it is still active
```

An old timestamp usually means the lock is stale (left behind).

## Common causes

| Cause | Lock stale? |
|-------|-------------|
| Another deploy to the same target is still running | No |
| A run was cancelled, failed, crashed or timed out mid-deploy | Yes |
| A local `databricks bundle deploy` was interrupted | Yes |

## Automatic fix in the pipeline

The `deploy` job in `databricks-deploy-pipeline.yml` has a step called
**Clear stale deploy lock**. It runs before **Deploy Databricks Asset Bundle**
when `liquibase_action` is `deploy`. It is skipped on a dry run.

The same step (and **Check for parallel deployments** below) is also in
`app-deploy-pipeline.yml`, `dashboard-deploy-pipeline.yml` and
`genie-deploy-pipeline.yml`. Those workflows have no `liquibase_action` input,
so in them the step runs on every non-dry-run deploy.

It looks for `<state_path>/deploy.lock` and then:

| Finding | Action |
|---------|--------|
| No lock | Deploy goes ahead |
| Lock older than 6 minutes | Deleted, deploy goes ahead |
| Lock 6 minutes old or newer | Wait only for the time left until the lock is 6 minutes old, then delete it if it is still there |
| Lookup fails (auth, network, permissions) | Step fails |

The limit is `LOCK_MAX_AGE_SEC` (`360`) in the step's `env` block.

**Limitation:** the step cannot tell a stale lock from a running deploy. A
long-running deploy can lose its lock to the next run.

## Parallel deployment check

Before the lock step, the `deploy` job runs **Check for parallel deployments**
(skipped on a dry run). It asks the GitHub API for in-progress runs in the
repository and looks for another `Deploy -> <target_env>` job for the **same
environment**. That covers the develop/release build's deploy, a manual
dispatch of the deploy pipeline, and chained deploys.

| Finding | Action |
|---------|--------|
| No other deploy to this env is running | Continues to the lock step |
| An earlier-started deploy to this env is running | Waits (checks every 30s) until it finishes |
| Still running after 20 minutes | Step fails. Re-run once the other deploy is done |
| GitHub API cannot be queried (e.g. no `actions: read`) | Warning, check is skipped, deploy continues |

Only deploys that **started earlier** are waited for, so two runs that start at
the same time cannot wait on each other. Limits are `PARALLEL_WAIT_MAX_SEC`
(`1200`) and `PARALLEL_POLL_SEC` (`30`) in the step's `env` block.

The check only sees runs in this repository. It does not see deploys started
from another repo or run locally with the Databricks CLI, so the stale-lock step
below stays as the safety net.
## Manual fix

Use this if the deploy still fails with "Failed to acquire deployment lock".

1. **Check for active runs.** In GitHub > Actions, look for `in progress` or
   `queued` deploy or build runs for the same target. If the lock owner is a
   person, ask them.
2. **Decide.**
   - A deploy is running: wait for it, then re-run. Do not force the lock.
   - No active run: the lock is stale, go to step 3.
   - Not sure: ask the lock owner or the team.
3. **Release the lock** (pick one):
      Delete the file: `databricks workspace delete "<workspace.root_path>/state/deploy.lock"`
     (default: `~/.bundle/<bundle_name>/<target>/state/deploy.lock`).
4. **Re-run the deploy** and check the **Deployment summary** step.

> `dab_force_deploy` adds `--force`, which is not the same as `--force-lock`.

## Prevention

- Do not cancel a deploy once the deploy step has started.
- Do not run manual deploys against pipeline-managed environments.
- Do not start a second deploy to an environment while one is running
  (including chained `chain_env` deploys).

## Environment guidance

| Environment | Guidance |
|-------------|----------|
| `dev` | Low risk once you have checked for active runs |
| `tst` / `stg` | Check for active runs and tell the team first |
| `prd` | Never force the lock without confirming that no deploy is running. Follow your change process |

> **Warning:** forcing the lock while another deploy is active can leave the
> bundle state inconsistent. Confirm that nothing is running first.
