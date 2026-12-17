set -e
BRANCH_NAME="${GITHUB_HEAD_REF:-${GITHUB_REF_NAME}}"
DESTROY_DAB="${DESTROY_DAB}"
DESTROY_BRANCH=""
if [[ "$DESTROY_DAB" == "true" ]]; then
  DESTROY_BRANCH="$BRANCH_NAME"
elif [[ "$BRANCH_NAME" == develop || "$BRANCH_NAME" == main || "$BRANCH_NAME" == release/* ]]; then
  MERGE_LINE=$(git log -1 --pretty=%B | grep 'Merge pull request' | head -1 || true)
  if [ -z "$MERGE_LINE" ]; then
    echo "No merge commit found -- skipping local DAB destroy."
    exit 0
  fi
  RAW_BRANCH=$(echo "$MERGE_LINE" | awk '{print $NF}' | tr -d '\n\r')
  DESTROY_BRANCH=$(echo "$RAW_BRANCH" | cut -d'/' -f2-)
else
  echo "Skipping DAB Destroy"
  exit 0
fi
echo "Destroying local DAB for branch: $DESTROY_BRANCH"
VERSION_TAG="${APP_VERSION}"
sed -i -e "s|VERSION_TAG|${VERSION_TAG}|g" databricks.yml
ENVIRONMENT="local"
DATABRICKS_FILE_PATH="databricks.yml"
# -- Patch branch placeholders ------------------------------------------------
FOLDER_BRANCH_NAME=$(echo "$DESTROY_BRANCH" | sed 's/\//\_/g')
sed -i -e "s|%%%BRANCH_NAME%%%|${DESTROY_BRANCH}|g"             "$DATABRICKS_FILE_PATH"
sed -i -e "s|%%%FOLDER_BRANCH_NAME%%%|${FOLDER_BRANCH_NAME}|g"  "$DATABRICKS_FILE_PATH"
sed -i -e "s|%%%MODI_BRANCH_NAME%%%|${DESTROY_BRANCH}|g"        "$DATABRICKS_FILE_PATH"
cat "$DATABRICKS_FILE_PATH"

# -- Repo-specific destroy (Jenkinsfile parity) -------------------------------
# script.sh "./cicd/exec/destroy/bundle/destroy-dab.sh
#            \"${DAB_LOCAL_ENV}\" \"${DATABRICKS_YML_PATH}\" \"${BRANCH_NAME}\""
if [[ "${GITHUB_REPOSITORY##*/}" == "edh-enterprise-dimension-manager-app" ]]; then
  export DAB_LOCAL_ENV="$ENVIRONMENT"
  export DATABRICKS_YML_PATH="$DATABRICKS_FILE_PATH"
  export BRANCH_NAME="$DESTROY_BRANCH"
  echo "Repo-specific local destroy for ${GITHUB_REPOSITORY##*/}"
  echo "Running: destroy-dab.sh ${DAB_LOCAL_ENV} ${DATABRICKS_YML_PATH} ${BRANCH_NAME}"
  bash ./cicd/exec/destroy/bundle/destroy-dab.sh \
    "${DAB_LOCAL_ENV}" \
    "${DATABRICKS_YML_PATH}" \
    "${BRANCH_NAME}"
  exit 0
fi

# -- Read App config from jobConfigs.json -------------------------------------
JOB_CONFIG_PATH='./cicd/pipelines/jobConfigs.json'
if [ ! -f "$JOB_CONFIG_PATH" ]; then
  echo "Error: JOB_CONFIG_PATH file '$JOB_CONFIG_PATH' does not exist."
  exit 1
fi
echo "==========================================="
echo "Databricks App DAB Destroy"
echo "==========================================="
echo "Target Environment : $ENVIRONMENT"
echo "Branch             : $DESTROY_BRANCH"
echo "==========================================="
echo ""
APP_NAME=$(jq -r '.Shared.dbx_app_name' "$JOB_CONFIG_PATH")
APP_RUN="false"
if [ -z "$APP_NAME" ] || [ "$APP_NAME" = "null" ]; then
  echo "[1/3] No dbx_app_name found in $JOB_CONFIG_PATH -- skipping App stop step."
else
  APP_RUN="true"
  APP_RESOURCE_NAME=$(jq -r '.Shared.dbx_app_resource_name' "$JOB_CONFIG_PATH")
  if [ -z "$APP_RESOURCE_NAME" ] || [ "$APP_RESOURCE_NAME" = "null" ]; then
    echo "Error: dbx_app_name found but dbx_app_resource_name is missing in $JOB_CONFIG_PATH"
    exit 1
  fi
  echo "[1/3] Target is local -- prefixing App Name with 'local-'"
  APP_NAME="local-${APP_NAME}"
  echo "App Name          : $APP_NAME"
  echo "App Bundle Key    : $APP_RESOURCE_NAME"
  export BUNDLE_VAR_app_name="$APP_NAME"
fi
echo ""
# -- Step 1: Bundle summary ---------------------------------------------------
echo "[1/3] Running bundle summary before destroy..."
databricks bundle summary -t "$ENVIRONMENT"
sleep 5
# -- Step 2: Stop the App resource --------------------------------------------
if [ "$APP_RUN" = "true" ]; then
  echo "[2/3] Stopping app '$APP_RESOURCE_NAME' before bundle destroy..."
  databricks bundle run "$APP_RESOURCE_NAME" --restart -t "$ENVIRONMENT" || {
    echo "Warning: Could not stop app '$APP_RESOURCE_NAME' -- it may already be stopped. Continuing with destroy."
  }
  echo "App stop requested."
else
  echo "[2/3] No App resource to stop -- skipping."
fi
echo ""
# -- Step 3: Destroy the bundle -----------------------------------------------
echo "[3/3] Destroying App DAB bundle for target '$ENVIRONMENT'..."
databricks bundle destroy -t "$ENVIRONMENT" --auto-approve
# -- Post-destroy: delete the app to avoid 409 on next deploy -----------------
if [ "$APP_RUN" = "true" ]; then
  echo "Checking if app '$APP_NAME' still exists after bundle destroy..."
  EXISTING_APP=$(databricks apps get "$APP_NAME" -t "$ENVIRONMENT" -o json 2>/dev/null || true)
  if [ -n "$EXISTING_APP" ]; then
    APP_STATE=$(echo "$EXISTING_APP" | jq -r '(.compute_status.state // "") | ascii_upcase' 2>/dev/null || true)
    echo "App '$APP_NAME' still exists (compute state: ${APP_STATE:-unknown})."
    if [ "$APP_STATE" = "DELETING" ]; then
      echo "App is already in DELETING state -- skipping the redundant delete call."
    else
      UPDATE_TIME=$(echo "$EXISTING_APP" | jq -r '.update_time // empty' 2>/dev/null || true)
      if [ -n "$UPDATE_TIME" ]; then
        UPDATE_EPOCH=$(date -d "$UPDATE_TIME" +%s 2>/dev/null || date -j -f "%Y-%m-%dT%H:%M:%S" "${UPDATE_TIME%%.*}" +%s 2>/dev/null || echo 0)
        NOW_EPOCH=$(date +%s)
        AGE_SECONDS=$(( NOW_EPOCH - UPDATE_EPOCH ))
        AGE_MINUTES=$(( AGE_SECONDS / 60 ))
        echo "App '$APP_NAME' was last updated ${AGE_MINUTES} minute(s) ago."
        if [ "$AGE_SECONDS" -lt 1200 ]; then
          echo "App '$APP_NAME' was updated less than 20 minutes ago -- skipping delete to avoid API rejection."
          echo "The app will be reused on the next deploy."
          echo ""
          echo "==========================================="
          echo "App DAB destroy completed successfully."
          echo "==========================================="
          exit 0
        fi
      fi
      echo "Requesting deletion of app '$APP_NAME' to prevent 409 on next deploy..."
      databricks apps delete "$APP_NAME" -t "$ENVIRONMENT"
    fi
    echo "Waiting for app deletion to complete..."
    WAIT=0
    until [ $WAIT -ge 120 ] || ! databricks apps get "$APP_NAME" -t "$ENVIRONMENT" > /dev/null 2>&1; do
      sleep 5
      WAIT=$((WAIT + 5))
      echo "  Still waiting for deletion... (${WAIT}s)"
    done
    if databricks apps get "$APP_NAME" -t "$ENVIRONMENT" > /dev/null 2>&1; then
      echo "Warning: app '$APP_NAME' is still present after ${WAIT}s -- proceeding."
    else
      echo "App '$APP_NAME' deleted successfully."
    fi
  else
    echo "App '$APP_NAME' already removed by bundle destroy."
  fi
fi
echo ""
echo "==========================================="
echo "App DAB destroy completed successfully."
echo "==========================================="
