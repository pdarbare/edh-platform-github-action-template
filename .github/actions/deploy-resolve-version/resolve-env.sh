set -euo pipefail
ENV="${TARGET_ENV}"
DOMAIN=$(jq -r '.Shared.domain'    cicd/pipelines/jobConfigs.json)
WORKFLOW=$(jq -r '.Shared.workflow' cicd/pipelines/jobConfigs.json)
DB_HOST=$(jq -r --arg env "$ENV" '.[$env]' cicd/pipelines/databricksHosts.json | sed 's|/$||')
DB_URL=$(jq -r --arg env "$ENV" '.[$env].dbUrl'              cicd/pipelines/liquibase_db_config.json)
WAREHOUSE_ID=$(jq -r --arg env "$ENV" '.[$env].warehousesId' cicd/pipelines/liquibase_db_config.json)
CATALOG=$(jq -r --arg env "$ENV" '.[$env].catalogName'       cicd/pipelines/liquibase_db_config.json)
SP_ID=$(jq -r --arg env "$ENV" '.[$env].spID'                cicd/pipelines/liquibase_db_config.json)
echo "ENV=$ENV"                     >> "$GITHUB_ENV"
echo "DOMAIN=$DOMAIN"               >> "$GITHUB_ENV"
echo "WORKFLOW=$WORKFLOW"           >> "$GITHUB_ENV"
echo "DB_HOST=$DB_HOST"             >> "$GITHUB_ENV"
echo "DATABRICKS_HOST=$DB_HOST"     >> "$GITHUB_ENV"
echo "DB_URL=$DB_URL"               >> "$GITHUB_ENV"
echo "WAREHOUSE_ID=$WAREHOUSE_ID"   >> "$GITHUB_ENV"
echo "CATALOG=$CATALOG"             >> "$GITHUB_ENV"
echo "SP_ID=$SP_ID"                 >> "$GITHUB_ENV"
echo "ENV:$ENV  DOMAIN:$DOMAIN  WORKFLOW:$WORKFLOW  DB_HOST:$DB_HOST"
if ! command -v terraform >/dev/null 2>&1; then
  echo "::error::Terraform is not installed on the runner image."
  exit 1
fi
TERRAFORM_BIN="$(command -v terraform)"
TERRAFORM_VERSION="$(terraform version -json 2>/dev/null | jq -r '.terraform_version' 2>/dev/null || terraform version | head -1 | grep -oE '[0-9]+\.[0-9]+\.[0-9]+')"
echo "Terraform binary  : $TERRAFORM_BIN"
echo "Terraform version : $TERRAFORM_VERSION"
echo "DATABRICKS_TF_EXEC_PATH=$TERRAFORM_BIN"   >> "$GITHUB_ENV"
echo "DATABRICKS_TF_VERSION=$TERRAFORM_VERSION" >> "$GITHUB_ENV"
