# Fetch the approver from the GitHub API
APPROVER=$(curl -s \
  -H "Authorization: Bearer ${GITHUB_TOKEN}" \
  -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}/approvals" \
  | jq -r '[.[] | select(.state == "approved")] | last | .user.login // "unknown"')

echo ""
echo "   Deployment approved"
echo "  Approved by : ${APPROVER}"
echo "  Target Env  : ${TARGET_ENV}"
echo "  Triggered by: ${GITHUB_ACTOR}"
echo "  Timestamp   : $(date -u)"
echo ""
echo "  Proceeding to deploy..."
echo "APPROVED_BY=${APPROVER}" >> "$GITHUB_ENV"
