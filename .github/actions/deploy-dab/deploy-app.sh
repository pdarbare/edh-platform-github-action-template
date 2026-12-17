set -e
[ "${DRY_RUN}" != "true" ] || { echo "DRY RUN -- skipping."; exit 0; }
[ "${FORCE_DEPLOY}" != "true" ] || { echo "Force deploy enabled -- passing --force flag."; export DATABRICKS_BUNDLE_FORCE=true; }
ENVIRONMENT="${TARGET_ENV}"
DEBUG_MODE="${DEBUG_MODE}"
TARGET="${ENVIRONMENT}"

# -- Repo-specific deploy (Jenkinsfile parity) -----------------------
# script.sh "./cicd/exec/deployment/bundle/deploy-dab.sh
#            \"${DAB_LOCAL_ENV}\" \"${DAB_DEBUG_MODE}\""
if [[ "${GITHUB_REPOSITORY##*/}" == "edh-enterprise-dimension-manager-app" ]]; then
  export DAB_LOCAL_ENV="$TARGET"
  export DAB_DEBUG_MODE="$DEBUG_MODE"
  echo "Repo-specific deploy for ${GITHUB_REPOSITORY##*/}"
  echo "Running: deploy-dab.sh ${DAB_LOCAL_ENV} ${DAB_DEBUG_MODE}"
  bash ./cicd/exec/deployment/bundle/deploy-dab.sh \
    "${DAB_LOCAL_ENV}" \
    "${DAB_DEBUG_MODE}"
  exit 0
fi

echo "==========================================="
echo "Databricks Deployment (DABs)"
echo "==========================================="
echo "Target Environment: $TARGET"
echo "==========================================="
echo ""
JOB_CONFIG_PATH='./cicd/pipelines/jobConfigs.json'
if [[ -f "$JOB_CONFIG_PATH" ]]; then
  echo "[1/3] Check if App is included in jobConfigs.json"
  echo "Retrieving Parameters from $JOB_CONFIG_PATH"
  echo "Note: app_name specified in databricks.yaml or resource yaml file will be overridden from $JOB_CONFIG_PATH"
  APP_NAME=$(jq -r '.Shared.dbx_app_name' "$JOB_CONFIG_PATH")
  if [ -z "$APP_NAME" ] || [ "$APP_NAME" = "null" ]; then
    APP_RUN="false"
  else
    APP_RUN="true"
    APP_RESOURCE_NAME=$(jq -r '.Shared.dbx_app_resource_name' "$JOB_CONFIG_PATH")
    if [ -z "$APP_RESOURCE_NAME" ] || [ "$APP_RESOURCE_NAME" = "null" ]; then
      echo "Error: dbx_app_name found. But dbx_app_resource_name not found in $JOB_CONFIG_PATH"
      exit 1
    fi
    if [ "$TARGET" = "local" ]; then
      echo "[1/3] Setting App Name based on Target..."
      echo "Target is $TARGET. Prefixing App Name with 'local-'"
      APP_NAME="local-${APP_NAME}"
    fi
    echo "App Name          : $APP_NAME"
    echo "App Bundle Key    : $APP_RESOURCE_NAME"
    export BUNDLE_VAR_app_name="$APP_NAME"
  fi
else
  echo "Error: JOB_CONFIG_PATH file '$JOB_CONFIG_PATH' does not exist."
  exit 1
fi
echo ""
echo "[2/3] Deploying with DABs..."
if [ "$DEBUG_MODE" = "true" ]; then
  echo "Running with debug mode enabled"
  databricks bundle deploy --debug -t "$TARGET"
  DEPLOY_EXIT_CODE=$?
else
  databricks bundle deploy -t "$TARGET"
  DEPLOY_EXIT_CODE=$?
fi
if [ $DEPLOY_EXIT_CODE -eq 0 ]; then
  echo "✓ Bundle deployment successful"
else
  echo "✗ Bundle deployment failed with exit code $DEPLOY_EXIT_CODE"
  exit 1
fi
if [ "$APP_RUN" = "true" ]; then
  echo "[3/3] Run app '$APP_RESOURCE_NAME' using DABs..."
  if [ "$DEBUG_MODE" = "true" ]; then
    databricks bundle run "$APP_RESOURCE_NAME" --debug -t "$TARGET"
    RUN_EXIT_CODE=$?
  else
    databricks bundle run "$APP_RESOURCE_NAME" -t "$TARGET"
    RUN_EXIT_CODE=$?
  fi
  if [ $RUN_EXIT_CODE -eq 0 ]; then
    echo "✓ App '$APP_RESOURCE_NAME' Started Successfully"
  else
    echo "✗ App '$APP_RESOURCE_NAME' Start Failed with exit code $RUN_EXIT_CODE"
    exit 1
  fi
else
  echo "[3/3] No App to run..."
fi
echo ""
echo "==========================================="
echo "✓ Deployment completed!"
echo "==========================================="
