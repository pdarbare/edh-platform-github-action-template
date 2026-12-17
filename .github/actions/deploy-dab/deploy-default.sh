set -euo pipefail
TARGET="${TARGET_ENV}"
DEBUG_MODE="${DEBUG_MODE}"
FORCE_DEPLOY="${FORCE_DEPLOY}"
[ "${DRY_RUN}" != "true" ] || { echo "DRY RUN -- skipping."; exit 0; }
DEPLOY_FLAGS="-t $TARGET --auto-approve"
[ "$DEBUG_MODE"   == "true" ] && DEPLOY_FLAGS="--debug $DEPLOY_FLAGS"
[ "$FORCE_DEPLOY" == "true" ] && DEPLOY_FLAGS="--force $DEPLOY_FLAGS"
echo "Running: databricks bundle deploy $DEPLOY_FLAGS"
databricks bundle deploy $DEPLOY_FLAGS
echo "Bundle deployment successful"
APP_NAME=$(jq -r '.Shared.dbx_app_name // empty' cicd/pipelines/jobConfigs.json)
if [ -n "$APP_NAME" ]; then
  APP_RESOURCE=$(jq -r '.Shared.dbx_app_resource_name' cicd/pipelines/jobConfigs.json)
  [ "$TARGET" == "local" ] && APP_NAME="local-${APP_NAME}"
  export BUNDLE_VAR_app_name="$APP_NAME"
  RUN_FLAGS="-t $TARGET"
  [ "$DEBUG_MODE" == "true" ] && RUN_FLAGS="--debug $RUN_FLAGS"
  databricks bundle run "$APP_RESOURCE" $RUN_FLAGS
  echo "App '$APP_RESOURCE' started successfully"
fi
