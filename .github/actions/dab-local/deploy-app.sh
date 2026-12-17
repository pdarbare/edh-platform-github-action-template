set -e
FOLDER_BRANCH_NAME=$(echo "$BRANCH_NAME" | tr '/' '_')
VERSION_TAG="${APP_VERSION}"
echo "BRANCH_NAME       : $BRANCH_NAME"
echo "FOLDER_BRANCH_NAME: $FOLDER_BRANCH_NAME"
echo "VERSION_TAG       : $VERSION_TAG"
sed -i \
  -e "s|VERSION_TAG|${VERSION_TAG}|g" \
  -e "s|%%%BRANCH_NAME%%%|${BRANCH_NAME}|g" \
  -e "s|%%%FOLDER_BRANCH_NAME%%%|${FOLDER_BRANCH_NAME}|g" \
  -e "s|%%%MODI_BRANCH_NAME%%%|${BRANCH_NAME}|g" \
  databricks.yml
echo "databricks.yml patched"
rm -rf .scanner .scannerwork .sonar tmp_exec
rm -f  sonar-issues.json
databricks bundle summary --target local
sleep 5
databricks bundle plan    --target local
ENVIRONMENT="local"
DEBUG_MODE="false"
TARGET="${ENVIRONMENT}"

# -- Repo-specific deploy (Jenkinsfile parity) -----------------------
# script.sh "./cicd/exec/deployment/bundle/deploy-dab.sh
#            \"${DAB_LOCAL_ENV}\" \"${DAB_DEBUG_MODE}\""
if [[ "${GITHUB_REPOSITORY##*/}" == "edh-enterprise-dimension-manager-app" ]]; then
  export DAB_LOCAL_ENV="$TARGET"
  export DAB_DEBUG_MODE="$DEBUG_MODE"
  echo "Repo-specific local deploy for ${GITHUB_REPOSITORY##*/}"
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
    echo "Target is $TARGET. Prefixing App Name with 'local-'"
    APP_NAME="local-${APP_NAME}"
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
databricks bundle deploy -t "$TARGET"
DEPLOY_EXIT_CODE=$?
if [ $DEPLOY_EXIT_CODE -eq 0 ]; then
  echo "✓ Bundle deployment successful"
else
  echo "✗ Bundle deployment failed with exit code $DEPLOY_EXIT_CODE"
  exit 1
fi
if [ "$APP_RUN" = "true" ]; then
  echo "[3/3] Run app '$APP_RESOURCE_NAME' using DABs..."
  databricks bundle run "$APP_RESOURCE_NAME" -t "$TARGET"
  RUN_EXIT_CODE=$?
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
