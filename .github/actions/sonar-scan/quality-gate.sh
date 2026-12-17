set -euo pipefail

# -- Resolve project key -------------------------------------------
if [ -n "${SONAR_PROJECT_KEY:-}" ]; then
  echo "  Using SONAR_PROJECT_KEY from env : $SONAR_PROJECT_KEY"
else
  echo "  SONAR_PROJECT_KEY env not set -- re-deriving from git remote..."
  GIT_REMOTE_URL=$(git config --get remote.origin.url)
  SONAR_PROJECT_NAME=$(basename "$GIT_REMOTE_URL" .git)
  ORG_NAME=$(basename "$(dirname "$GIT_REMOTE_URL")")
  if [ -n "${SONAR_ORGANIZATION:-}" ]; then
    SONAR_PROJECT_KEY="${SONAR_ORGANIZATION}_${SONAR_PROJECT_NAME}"
  else
    SONAR_PROJECT_KEY="${ORG_NAME}_${SONAR_PROJECT_NAME}"
  fi
  echo "  Derived SONAR_PROJECT_KEY : $SONAR_PROJECT_KEY"
fi

# -- Resolve branch name -------------------------------------------
if [[ "${EVENT_NAME}" == "pull_request" ]]; then
  BRANCH_NAME="${HEAD_REF}"
else
  BRANCH_NAME="${GITHUB_HEAD_REF:-${GITHUB_REF_NAME}}"
fi

echo "=============================================================="
echo "  SonarQube Quality Gate Results"
echo "  Project Key  : $SONAR_PROJECT_KEY"
echo "  Branch       : $BRANCH_NAME"
echo "  Event        : ${EVENT_NAME}"
echo "=============================================================="

# -- Poll for analysis to complete via report-task.txt -------------
MAX_RETRIES=30
SLEEP_SECONDS=10
TASK_ID=""
DASHBOARD_URL=""

if [ -f ".scannerwork/report-task.txt" ]; then
  echo ""
  echo "  report-task.txt contents:"
  echo "  ----------------------------------------------------------"
  cat .scannerwork/report-task.txt | while IFS= read -r line; do
    echo "    $line"
  done
  echo "  ----------------------------------------------------------"
  TASK_ID=$(grep 'ceTaskId='     .scannerwork/report-task.txt | cut -d'=' -f2  | tr -d '[:space:]' || true)
  DASHBOARD_URL=$(grep 'dashboardUrl=' .scannerwork/report-task.txt | cut -d'=' -f2- | tr -d '[:space:]' || true)
  echo "  Task ID      : ${TASK_ID:-not found}"
  echo "  Dashboard    : ${DASHBOARD_URL:-not found}"
else
  echo "  [WARNING]  .scannerwork/report-task.txt not found."
fi

ORG_QUERY=""
if [ -n "${SONAR_ORGANIZATION:-}" ]; then
  ORG_QUERY="&organization=${SONAR_ORGANIZATION}"
fi

# -- Poll CE task until SUCCESS or FAILED --------------------------
if [ -n "$TASK_ID" ]; then
  echo ""
  echo "  Polling analysis task status..."
  for i in $(seq 1 $MAX_RETRIES); do
    TASK_RESPONSE=$(curl -fsSL \
      -H "Authorization: Bearer ${SONAR_TOKEN}" \
      "${SONAR_HOST_URL}/api/ce/task?id=${TASK_ID}${ORG_QUERY}" 2>/dev/null || echo '{}')

    TASK_STATUS=$(echo "$TASK_RESPONSE" | jq -r '.task.status // "UNKNOWN"' 2>/dev/null || echo "UNKNOWN")
    echo "  [Poll $i/$MAX_RETRIES] Task status: $TASK_STATUS"

    if [[ "$TASK_STATUS" == "SUCCESS" ]]; then
      echo "  [OK] Analysis task completed successfully."
      break
    elif [[ "$TASK_STATUS" == "FAILED" || "$TASK_STATUS" == "CANCELLED" ]]; then
      echo "::error::[FAILED] SonarQube analysis task $TASK_STATUS."
      exit 1
    fi

    if [[ $i -eq $MAX_RETRIES ]]; then
      echo "  [WARNING]  Analysis task did not complete within $((MAX_RETRIES * SLEEP_SECONDS))s."
    fi

    sleep $SLEEP_SECONDS
  done
fi

# -- Build API URL -------------------------------------------------
echo ""
if [[ "${SONAR_ANALYZE_MAIN:-}" == "true" ]]; then
  API_URL="${SONAR_HOST_URL}/api/qualitygates/project_status?projectKey=${SONAR_PROJECT_KEY}${ORG_QUERY}"
  echo "  API mode : Main branch (free plan cannot read non-main branch results)"
elif [[ "${EVENT_NAME}" == "pull_request" ]]; then
  PR_NUMBER="${PR_NUMBER}"
  API_URL="${SONAR_HOST_URL}/api/qualitygates/project_status?projectKey=${SONAR_PROJECT_KEY}&pullRequest=${PR_NUMBER}${ORG_QUERY}"
  echo "  API mode : Pull Request (#${PR_NUMBER})"
else
  BRANCH_ENCODED=$(echo "$BRANCH_NAME" | sed 's|/|%2F|g')
  API_URL="${SONAR_HOST_URL}/api/qualitygates/project_status?projectKey=${SONAR_PROJECT_KEY}&branch=${BRANCH_ENCODED}${ORG_QUERY}"
  echo "  API mode : Branch ($BRANCH_NAME)"
fi

echo "  API URL  : $API_URL"

# -- Fetch quality gate status -------------------------------------
QG_HTTP=$(curl -sS -o /tmp/sonar-qg.json -w "%{http_code}" \
  -H "Authorization: Bearer ${SONAR_TOKEN}" \
  "$API_URL" || true)
QG_RESPONSE=$(cat /tmp/sonar-qg.json 2>/dev/null || echo '{}')
echo "  HTTP status : ${QG_HTTP:-curl-failed}"

# -- Debug: print raw response -------------------------------------
echo ""
echo "  -- Raw Quality Gate API response --"
echo "$QG_RESPONSE" | jq '.' 2>/dev/null || echo "$QG_RESPONSE"
echo "  ------------------------------------"

# -- Parse status --------------------------------------------------
QG_STATUS=$(echo "$QG_RESPONSE" | jq -r '
  if .projectStatus.status != null then
    .projectStatus.status
  elif .status != null then
    .status
  else
    "UNKNOWN"
  end
' 2>/dev/null || echo "UNKNOWN")

# -- Parse conditions ----------------------------------------------
CONDITIONS=$(echo "$QG_RESPONSE" | jq '
  if .projectStatus.conditions != null then
    .projectStatus.conditions
  elif .conditions != null then
    .conditions
  else
    []
  end
' 2>/dev/null || echo '[]')

CONDITION_COUNT=$(echo "$CONDITIONS" | jq 'length' 2>/dev/null || echo "0")

echo ""
echo "=============================================================="
echo "  Quality Gate Status : $QG_STATUS"
echo "  Branch              : $BRANCH_NAME"
echo "=============================================================="

# -- Print each condition result -----------------------------------
if [[ "$CONDITION_COUNT" -gt 0 ]]; then
  echo ""
  echo "  Conditions ($CONDITION_COUNT):"
  echo "  ----------------------------------------------------------"
  printf "  %-6s %-45s %-12s %-12s %-12s\n" "Status" "Metric" "Actual" "Threshold" "Comparator"
  echo "  ----------------------------------------------------------"
  echo "$CONDITIONS" | jq -c '.[]' | while IFS= read -r condition; do
    STATUS=$(echo     "$condition" | jq -r '.status         // "N/A"')
    METRIC=$(echo     "$condition" | jq -r '.metricKey      // "N/A"')
    ACTUAL=$(echo     "$condition" | jq -r '.actualValue    // "N/A"')
    THRESHOLD=$(echo  "$condition" | jq -r '.errorThreshold // "N/A"')
    COMPARATOR=$(echo "$condition" | jq -r '.comparator     // "N/A"')
    if [[ "$STATUS" == "OK" ]];      then ICON="[OK]"
    elif [[ "$STATUS" == "ERROR" ]]; then ICON="[FAILED]"
    else ICON="[WARNING] "; fi
    printf "  %s %-4s %-45s %-12s %-12s %-12s\n" \
      "$ICON" "$STATUS" "$METRIC" "$ACTUAL" "$THRESHOLD" "$COMPARATOR"
  done
else
  echo "  No conditions found."
fi

echo ""
echo "=============================================================="
BRANCH_ENCODED=$(echo "$BRANCH_NAME" | sed 's|/|%2F|g')
if [ -n "${DASHBOARD_URL:-}" ]; then
  echo "  Dashboard : $DASHBOARD_URL"
else
  echo "  Dashboard : ${SONAR_HOST_URL}/dashboard?id=${SONAR_PROJECT_KEY}&branch=${BRANCH_ENCODED}"
fi
echo "=============================================================="

# -- Set output ----------------------------------------------------
echo "quality_gate_status=${QG_STATUS}" >> "$GITHUB_OUTPUT"

# -- Fail the build on ERROR or UNKNOWN ----------------------------
if [[ "$QG_STATUS" == "ERROR" ]]; then
  echo ""
  echo "::error::[FAILED] Quality Gate FAILED -- build blocked."
  echo "::error::   Project   : $SONAR_PROJECT_KEY"
  echo "::error::   Branch    : $BRANCH_NAME"
  echo "::error::   Status    : $QG_STATUS"
  echo "::error::   Dashboard : ${DASHBOARD_URL:-${SONAR_HOST_URL}/dashboard?id=${SONAR_PROJECT_KEY}&branch=${BRANCH_ENCODED}}"
  echo "::error::   Please fix the issues above before merging."
  exit 1
elif [[ "$QG_STATUS" == "OK" ]]; then
  echo "  [OK] Quality Gate PASSED -- build can proceed."
elif [[ "$QG_STATUS" == "UNKNOWN" || "$QG_STATUS" == "null" || -z "$QG_STATUS" ]]; then
  echo ""
  echo "::error::[FAILED] Quality Gate status could not be determined."
  echo "::error::   Project   : $SONAR_PROJECT_KEY"
  echo "::error::   Branch    : $BRANCH_NAME"
  echo "::error::   API URL   : $API_URL"
  echo "::error::   Raw response printed above -- check SonarQube project/branch exists."
  exit 1
else
  echo "  [WARNING]  Quality Gate status is '$QG_STATUS' -- proceeding with warning."
fi
