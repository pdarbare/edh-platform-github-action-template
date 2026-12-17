set -euo pipefail
ENV="${TARGET_ENV}"
DB_URL=$(jq -r --arg env "$ENV" '.[$env].dbUrl'              cicd/pipelines/liquibase_db_config.json)
WAREHOUSE_ID=$(jq -r --arg env "$ENV" '.[$env].warehousesId' cicd/pipelines/liquibase_db_config.json)
CATALOG=$(jq -r --arg env "$ENV" '.[$env].catalogName'       cicd/pipelines/liquibase_db_config.json)
SP_ID=$(jq -r --arg env "$ENV" '.[$env].spID'                cicd/pipelines/liquibase_db_config.json)
echo "DB_URL=$DB_URL"             >> "$GITHUB_ENV"
echo "WAREHOUSE_ID=$WAREHOUSE_ID" >> "$GITHUB_ENV"
echo "CATALOG=$CATALOG"           >> "$GITHUB_ENV"
echo "SP_ID=$SP_ID"               >> "$GITHUB_ENV"
echo "Liquibase config resolved for env: $ENV"
