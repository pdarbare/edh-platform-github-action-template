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

# SonarQube Cloud requires Java 21. Skip the scanner JRE download only when the
# runner already provides Java 21 or newer; otherwise let the scanner provision it.
SKIP_JRE_LINE=""
if command -v java >/dev/null 2>&1; then
  JAVA_MAJOR=$(java -version 2>&1 | sed -n '1s/.*version "\([0-9][0-9]*\).*/\1/p')
  if [ "${JAVA_MAJOR:-0}" -ge 21 ]; then
    SKIP_JRE_LINE="sonar.scanner.skipJreProvisioning=true"
    echo "Using the runner's Java ${JAVA_MAJOR} for the scanner (no Java download)"
  else
    echo "Runner Java ${JAVA_MAJOR:-unknown} is below 21; the scanner will provision a supported JRE"
  fi
fi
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
echo "sonar-project.properties written"

# -- Debug: confirm outputs written --------------------------------
echo ""
echo "  -- Outputs written --"
echo "  reachable         : true"
echo "  sonar_project_key : $SONAR_PROJECT_KEY"
