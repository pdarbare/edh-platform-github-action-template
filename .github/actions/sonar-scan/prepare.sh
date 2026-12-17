set -euo pipefail
SONAR_ORG_QS=""
if [ -n "${SONAR_ORGANIZATION:-}" ]; then
  SONAR_ORG_QS="?organization=${SONAR_ORGANIZATION}"
fi
if ! SONAR_SERVER_VERSION=$(curl -fsSL --connect-timeout 5 --max-time 8 \
    "${SONAR_HOST_URL}/api/server/version${SONAR_ORG_QS}" \
    -H "Authorization: Bearer ${SONAR_TOKEN}" 2>/dev/null); then
  echo "WARNING: Cannot reach SonarQube at ${SONAR_HOST_URL} -- skipping scan."
  echo "reachable=false"      >> "$GITHUB_OUTPUT"
  echo "sonar_project_key="   >> "$GITHUB_OUTPUT"
  exit 0
fi
echo "SonarQube reachable -- proceeding"
echo "reachable=true" >> "$GITHUB_OUTPUT"
# Skip the scan when this push changed nothing the scan analyses (sonar.inclusions: py, ipynb, yaml, yml, sql;
# sonar.exclusions: tests, generated, vendor, lock files). Documentation, generated changelogs and similar pushes
# cannot change the result. Anything uncertain (first push of a branch, manual run, unknown base commit) scans.
if [ "${GITHUB_EVENT_NAME}" = "push" ] && [ -n "${PUSH_BEFORE:-}" ] \
    && [ "${PUSH_BEFORE}" != "0000000000000000000000000000000000000000" ] \
    && git cat-file -e "${PUSH_BEFORE}^{commit}" 2>/dev/null; then
  CHANGED_FILES=$(git diff --name-only "${PUSH_BEFORE}" "${GITHUB_SHA}" || true)
  if [ -n "${CHANGED_FILES}" ] \
      && ! echo "${CHANGED_FILES}" \
        | grep -Ev '(^|/)(tests|generated|vendor|__pycache__|\.pytest_cache)/|\.lock\.yml$' \
        | grep -Eq '\.(py|ipynb|ya?ml|sql)$'; then
    echo "No analysed file changed in this push (only documentation or other files) -- skipping the scan."
    echo "reachable=false"      >> "$GITHUB_OUTPUT"
    echo "sonar_project_key="   >> "$GITHUB_OUTPUT"
    exit 0
  fi
fi
# the server version keys the scanner cache: a server upgrade changes the plugins, so the cache is rebuilt then
echo "server_version=${SONAR_SERVER_VERSION}" >> "$GITHUB_OUTPUT"

GIT_REMOTE_URL=$(git config --get remote.origin.url)
SONAR_PROJECT_NAME=$(basename "$GIT_REMOTE_URL" .git)
ORG_NAME=$(basename "$(dirname "$GIT_REMOTE_URL")")
if [ -n "${SONAR_ORGANIZATION:-}" ]; then
  SONAR_PROJECT_KEY="${SONAR_ORGANIZATION}_${SONAR_PROJECT_NAME}"
else
  SONAR_PROJECT_KEY="${ORG_NAME}_${SONAR_PROJECT_NAME}"
fi

echo "sonarProjectKey : $SONAR_PROJECT_KEY"
echo "sonarProjectName: $SONAR_PROJECT_NAME"
echo "APP_VERSION     : $APP_VERSION"

# -- Write output -- this is what quality gate step reads ----------
echo "sonar_project_key=${SONAR_PROJECT_KEY}" >> "$GITHUB_OUTPUT"

# -- Also write to GITHUB_ENV so all subsequent steps can use it ---
echo "SONAR_PROJECT_KEY=${SONAR_PROJECT_KEY}" >> "$GITHUB_ENV"

# SonarQube Cloud Free can analyze a feature branch, but it refuses to return
# that branch's quality gate. Analyze the project main branch instead so the
# gate can be read. Paid organizations keep normal branch analysis.
SONAR_ANALYZE_MAIN=false
SCANNER_ARGS=""
if [ -n "${SONAR_ORGANIZATION:-}" ]; then
  ORG_JSON=$(curl -sS --connect-timeout 5 --max-time 8 \
    -H "Authorization: Bearer ${SONAR_TOKEN}" \
    "${SONAR_HOST_URL}/api/navigation/organization?organization=${SONAR_ORGANIZATION}" || true)
  SUBSCRIPTION=$(echo "$ORG_JSON" | jq -r '.organization.subscription // empty' 2>/dev/null || true)
  echo "Sonar organization subscription: ${SUBSCRIPTION:-unknown}"
  if [ "$SUBSCRIPTION" != "FREE" ]; then
    PROBE_BRANCH="${GITHUB_HEAD_REF:-${GITHUB_REF_NAME:-}}"
    if [ -n "$PROBE_BRANCH" ]; then
      PROBE_ENCODED=$(printf '%s' "$PROBE_BRANCH" | sed 's|/|%2F|g')
      PROBE_BODY=$(curl -sS --connect-timeout 5 --max-time 8 \
        -H "Authorization: Bearer ${SONAR_TOKEN}" \
        "${SONAR_HOST_URL}/api/qualitygates/project_status?projectKey=${SONAR_PROJECT_KEY}&branch=${PROBE_ENCODED}&organization=${SONAR_ORGANIZATION}" || true)
      if echo "$PROBE_BODY" | grep -q "not allowed to access data from non main branches"; then
        SUBSCRIPTION="FREE"
        echo "Sonar refused non-main branch results for this organization."
      fi
    fi
  fi
  if [ "$SUBSCRIPTION" = "FREE" ]; then
    SONAR_ANALYZE_MAIN=true
    SCANNER_ARGS="-Dsonar.branch.autoconfig.disabled=true"
    echo "Free plan cannot read non-main branch results. Analyzing the project main branch."
  fi
fi
echo "sonar_analyze_main=${SONAR_ANALYZE_MAIN}" >> "$GITHUB_OUTPUT"
echo "scanner_args=${SCANNER_ARGS}" >> "$GITHUB_OUTPUT"
echo "SONAR_ANALYZE_MAIN=${SONAR_ANALYZE_MAIN}" >> "$GITHUB_ENV"

# SonarQube Cloud requires Java 21. The scanner CLI bundles Java 17 and sets
# JAVA_HOME to that runtime, so JRE provisioning must stay enabled.
SKIP_JRE_LINE=""
echo "Leaving Sonar scanner JRE provisioning enabled so SonarQube Cloud can use Java 21"
EXTERNAL_ISSUES_LINE=""
if [ -f "sonar-issues.json" ]; then
  echo "sonar-issues.json found -- including externalIssuesReportPaths"
  EXTERNAL_ISSUES_LINE="sonar.externalIssuesReportPaths=sonar-issues.json"
fi
ORGANIZATION_LINE=""
if [ -n "${SONAR_ORGANIZATION:-}" ]; then
  ORGANIZATION_LINE="sonar.organization=${SONAR_ORGANIZATION}"
fi
cat > sonar-project.properties <<EOF
sonar.projectKey=${SONAR_PROJECT_KEY}
sonar.projectName=${SONAR_PROJECT_NAME}
sonar.projectVersion=${APP_VERSION}
sonar.host.url=${SONAR_HOST_URL}
${ORGANIZATION_LINE}
sonar.sources=src,resources
sonar.inclusions=**/*.py,**/*.ipynb,**/*.yaml,**/*.yml,**/*.sql
sonar.exclusions=**/tests/**,**/__pycache__/**,**/.pytest_cache/**,**/*.lock.yml,**/generated/**,**/vendor/**
sonar.java.binaries=.
sonar.sourceEncoding=UTF-8
sonar.yaml.activate=true
${SKIP_JRE_LINE}
${EXTERNAL_ISSUES_LINE}
EOF
if [ "$SONAR_ANALYZE_MAIN" = "true" ]; then
  echo "sonar.branch.autoconfig.disabled=true" >> sonar-project.properties
fi
echo "sonar-project.properties written"

# -- Debug: confirm outputs written --------------------------------
echo ""
echo "  -- Outputs written --"
echo "  reachable         : true"
echo "  sonar_project_key : $SONAR_PROJECT_KEY"
