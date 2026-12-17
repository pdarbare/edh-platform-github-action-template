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
FOLDER_BRANCH=$(echo "$DESTROY_BRANCH" | sed 's/\//_/g')
VERSION_TAG="${APP_VERSION}"
sed -i \
  -e "s|VERSION_TAG|${VERSION_TAG}|g" \
  -e "s|%%%BRANCH_NAME%%%|${DESTROY_BRANCH}|g" \
  -e "s|%%%FOLDER_BRANCH_NAME%%%|${FOLDER_BRANCH}|g" \
  -e "s|%%%MODI_BRANCH_NAME%%%|${DESTROY_BRANCH}|g" \
  databricks.yml
databricks bundle summary --target local
sleep 5
databricks bundle destroy --target local --auto-approve
echo "Local DAB destroy succeeded"
