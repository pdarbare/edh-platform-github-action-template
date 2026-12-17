set -euo pipefail
BRANCH_NAME="${GITHUB_HEAD_REF:-${GITHUB_REF_NAME}}"
FOLDER_BRANCH_NAME=$(echo "$BRANCH_NAME" | tr '/' '_')
MODI_BRANCH_NAME=$(echo "$BRANCH_NAME" | sed 's|.*/||')
sed -i \
  -e "s|VERSION_TAG|${APP_SOURCE}|g" \
  -e "s|%%%BRANCH_NAME%%%|${BRANCH_NAME}|g" \
  -e "s|%%%FOLDER_BRANCH_NAME%%%|${FOLDER_BRANCH_NAME}|g" \
  -e "s|%%%MODI_BRANCH_NAME%%%|${MODI_BRANCH_NAME}|g" \
  databricks.yml
echo "databricks.yml patched (app_source=${APP_SOURCE})"
echo "=== bundle validate ==="
databricks bundle validate --target "${TARGET_ENV}"
echo "=== bundle summary ==="
rm -rf .scanner .scannerwork .sonar && rm -f sonar-issues.json
databricks bundle summary --target "${TARGET_ENV}"
echo "=== bundle plan ==="
databricks bundle plan --target "${TARGET_ENV}"
