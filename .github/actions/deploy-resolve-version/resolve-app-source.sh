set -euo pipefail
APP_SOURCE="${APP_SOURCE_INPUT}"
TARGET_ENV="${TARGET_ENV}"
TRIGGER_REF="${GITHUB_REF}"
TRIGGER_BRANCH="${TRIGGER_REF#refs/heads/}"

echo ""
echo "  Resolve app_source"
echo "  Input app_source : '${APP_SOURCE}'"
echo "  Target Env       : $TARGET_ENV"
echo "  Trigger Branch   : $TRIGGER_BRANCH"
echo ""

if [ -n "$APP_SOURCE" ]; then
  #  app_source provided -- use as-is 
  echo "  app_source provided -- using input value: $APP_SOURCE"
  # Strip v prefix; remember -SNAPSHOT (develop -> dev deploys the branch checkout)
  APP_SOURCE="${APP_SOURCE#v}"
  IS_SNAPSHOT_DEPLOY="false"
  if [[ "$APP_SOURCE" == *-SNAPSHOT ]]; then IS_SNAPSHOT_DEPLOY="true"; fi
  APP_SOURCE="${APP_SOURCE%-SNAPSHOT}"
else
  #  app_source empty -- resolve from application.properties 
  echo "  app_source is empty -- resolving from application.properties..."

  #  Determine which branch to read from based on target env 
  case "$TARGET_ENV" in
    dev)     READ_BRANCH="origin/develop"           ;;
    tst|stg) READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
    prd)     READ_BRANCH="origin/main"              ;;
    sbx)     READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
    *)       READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
  esac

  echo "  Reading application.properties from : $READ_BRANCH"

  APP_SOURCE=$(git show "${READ_BRANCH}:application.properties" 2>/dev/null \
    | grep '^APP_VERSION=' \
    | cut -d'=' -f2 \
    | tr -d '[:space:]') || true

  if [ -z "$APP_SOURCE" ]; then
    echo "::error:: Could not resolve app_source from '${READ_BRANCH}:application.properties'."
    echo "::error::   Please ensure application.properties exists on branch: ${READ_BRANCH}"
    echo "::error::   Or provide app_source explicitly as an input."
    exit 1
  fi

  # Strip -SNAPSHOT suffix; remember it (develop -> dev deploys the branch checkout)
  IS_SNAPSHOT_DEPLOY="false"
  if [[ "$APP_SOURCE" == *-SNAPSHOT ]]; then IS_SNAPSHOT_DEPLOY="true"; fi
  APP_SOURCE="${APP_SOURCE%-SNAPSHOT}"
  echo "  Resolved app_source from application.properties: $APP_SOURCE"
fi

echo ""
echo "  Final app_source : $APP_SOURCE"
echo "  Final app_tag    : v${APP_SOURCE}"

#  Set as env var for all subsequent steps 
echo "APP_SOURCE=${APP_SOURCE}" >> "$GITHUB_ENV"
echo "app_source=${APP_SOURCE}" >> "$GITHUB_OUTPUT"
echo "app_tag=v${APP_SOURCE}"   >> "$GITHUB_OUTPUT"

# SNAPSHOT deploys are only supported for databricks assets.
if [[ "${ALLOW_SNAPSHOT:-false}" != "true" ]]; then
  IS_SNAPSHOT_DEPLOY="false"
fi

# SNAPSHOT (develop -> dev): no tag and no S3 artifact, the branch checkout is deployed
if [[ "$IS_SNAPSHOT_DEPLOY" == "true" ]]; then
  CHAIN_ENV="${CHAIN_ENV}"
  if [[ "$TARGET_ENV" != "dev" ]]; then
    echo "::error::[FAILED] DEPLOY FAILED - a SNAPSHOT version can only be deployed to dev."
    echo "::error::   app_source : ${APP_SOURCE}-SNAPSHOT"
    echo "::error::   Target Env : $TARGET_ENV"
    echo "::error::   SNAPSHOT builds are never tagged or published, so only dev (from the develop branch) can deploy them."
    exit 1
  fi
  if [[ -n "$CHAIN_ENV" && "$CHAIN_ENV" != "NONE" ]]; then
    echo "::error::[FAILED] DEPLOY FAILED - a SNAPSHOT version cannot be chained to '$CHAIN_ENV'."
    echo "::error::   Set chain_env to NONE, or deploy a tagged release (X.Y.Z-rc.N) instead."
    exit 1
  fi
  echo "  SNAPSHOT deploy -- tag check, tag checkout and S3 download are skipped; the branch checkout is deployed."
fi
echo "DEPLOY_FROM_BRANCH=${IS_SNAPSHOT_DEPLOY}" >> "$GITHUB_ENV"
