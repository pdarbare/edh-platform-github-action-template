#!/usr/bin/env bash
set -euo pipefail

ENV_NAME=$(echo "${TARGET_ENV:?TARGET_ENV required}" | tr '[:upper:]' '[:lower:]')
PROFILE="${DATABRICKS_PROFILE:-DEFAULT}"
JOB_CONFIG_FILE="cicd/pipelines/jobConfigs.json"
HOST_FILE="cicd/pipelines/databricksHosts.json"

if [ ! -f "$JOB_CONFIG_FILE" ]; then
  echo "ERROR: $JOB_CONFIG_FILE not found in caller repository."
  exit 1
fi

if [ ! -f "$HOST_FILE" ]; then
  echo "ERROR: $HOST_FILE not found in caller repository."
  exit 1
fi

DOMAIN_NAME=$(jq -er '.Shared.domain' "$JOB_CONFIG_FILE" | tr '[:upper:]' '[:lower:]')

DB_HOST=$(jq -er --arg domain "$DOMAIN_NAME" --arg env "$ENV_NAME" '
  if type == "object" and has($domain) then .[$domain][$env] else .[$env] end
' "$HOST_FILE" | sed 's|/$||')

if [ -z "$DB_HOST" ] || [ "$DB_HOST" = "null" ]; then
  echo "ERROR: Databricks host not found for domain=${DOMAIN_NAME}, env=${ENV_NAME}."
  exit 1
fi

DOMAIN_UPPER=$(echo "$DOMAIN_NAME" | tr '[:lower:]' '[:upper:]')
ENV_UPPER=$(echo "$ENV_NAME" | tr '[:lower:]' '[:upper:]')
EXPECTED_CLIENT_ID_SECRET="DATABRICKS_${DOMAIN_UPPER}_${ENV_UPPER}_CLIENT_ID"
EXPECTED_CLIENT_SECRET_SECRET="DATABRICKS_${DOMAIN_UPPER}_${ENV_UPPER}_CLIENT_SECRET"

if [ -z "${DATABRICKS_CLIENT_ID:-}" ] || [ -z "${DATABRICKS_CLIENT_SECRET:-}" ]; then
  echo "ERROR: Missing Databricks credentials."
  echo "Expected GitHub secrets: ${EXPECTED_CLIENT_ID_SECRET} and ${EXPECTED_CLIENT_SECRET_SECRET}."
  echo "These should be mapped dynamically by the workflow before calling this action."
  exit 1
fi

{
  echo "DOMAIN_NAME=$DOMAIN_NAME"
  echo "DB_HOST=$DB_HOST"
  echo "DATABRICKS_HOST=$DB_HOST"
} >> "$GITHUB_ENV"

CFG_PATH="$HOME/.databrickscfg"
{
  echo "[$PROFILE]"
  echo "host          = $DB_HOST"
  echo "client_id     = $DATABRICKS_CLIENT_ID"
  echo "client_secret = $DATABRICKS_CLIENT_SECRET"
} > "$CFG_PATH"
chmod 600 "$CFG_PATH"

echo "Databricks configured for domain=${DOMAIN_NAME}, env=${ENV_NAME}, host=${DB_HOST}, profile=${PROFILE}."
