set -euo pipefail
FOLDER_BRANCH_NAME=$(echo "$BRANCH_NAME" | tr '/' '_')
VERSION_TAG="${APP_VERSION}"
echo "BRANCH_NAME       : $BRANCH_NAME"
echo "FOLDER_BRANCH_NAME: $FOLDER_BRANCH_NAME"
echo "VERSION_TAG       : $VERSION_TAG"
sed -i \
  -e "s|VERSION_TAG|${VERSION_TAG}|g" \
  -e "s|%%%BRANCH_NAME%%%|${BRANCH_NAME}|g" \
  -e "s|%%%FOLDER_BRANCH_NAME%%%|${FOLDER_BRANCH_NAME}|g" \
  -e "s|%%%MODI_BRANCH_NAME%%%|${FOLDER_BRANCH_NAME}|g" \
  databricks.yml
echo "databricks.yml patched"
rm -rf .scanner .scannerwork .sonar tmp_exec
rm -f  sonar-issues.json
databricks bundle summary --target local
sleep 5
databricks bundle plan    --target local
databricks bundle deploy  --target local --auto-approve
echo "Local DAB deploy succeeded"
