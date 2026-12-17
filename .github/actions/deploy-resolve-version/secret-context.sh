set -euo pipefail
DOMAIN_UPPER=$(jq -er '.Shared.domain' cicd/pipelines/jobConfigs.json | tr '[:lower:]' '[:upper:]')
ENV_UPPER=$(echo "${TARGET_ENV}" | tr '[:lower:]' '[:upper:]')
echo "domain_upper=$DOMAIN_UPPER" >> "$GITHUB_OUTPUT"
echo "env_upper=$ENV_UPPER"       >> "$GITHUB_OUTPUT"
echo "Using Databricks secret prefix: EDH_DBXWF_${DOMAIN_UPPER}_${ENV_UPPER}_*"
