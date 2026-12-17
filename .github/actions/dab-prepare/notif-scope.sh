# on unless prd host is known and is not enterprise workspace (missing or bad file keeps check on)
prd=$(jq -r '.prd // ""' cicd/pipelines/databricksHosts.json 2>/dev/null || true)
if [[ -n "$prd" && "$prd" != *"edh-enterprise-ws-prd"* ]]; then
  echo "check=false" >> "$GITHUB_OUTPUT"
else
  echo "check=true" >> "$GITHUB_OUTPUT"
fi
