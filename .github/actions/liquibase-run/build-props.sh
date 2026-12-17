set -euo pipefail
export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"

# -- Generate OBO token via LIQUIBASE profile ----------------------
sed -i -e "s|DEFAULT|LIQUIBASE|g" "$HOME/.databrickscfg"
ACCESS_TOKEN=$(databricks token-management create-obo-token "$SP_ID" \
  --comment "OBO token for build-pipeline liquibase" \
  --lifetime-seconds 3600 \
  --profile LIQUIBASE | jq -r '.token_value')
[ -n "$ACCESS_TOKEN" ] && [ "$ACCESS_TOKEN" != "null" ] || { echo "ERROR: OBO token creation failed."; exit 1; }
echo "OBO token created (lifetime: 3600s)"
sed -i -e "s|LIQUIBASE|DEFAULT|g" "$HOME/.databrickscfg"

# -- Discover changelog files and build index -----------------------
mkdir -p tmp
CHANGELOG_INDEX="tmp/liquibase-changelogs.tsv"
: > "$CHANGELOG_INDEX"

APP_VERSION_LB="${APP_VERSION#v}"
APP_VERSION_LB="${APP_VERSION_LB%-SNAPSHOT}"
RELEASE_VERSION=""
if [[ "$APP_VERSION_LB" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  RELEASE_VERSION="${APP_VERSION_LB%.*}"
fi
echo "Liquibase version filter : ${RELEASE_VERSION:-ALL}"

for LAYER in bronze txn silver gold platinum; do
  if [ -n "$RELEASE_VERSION" ]; then
    SEARCH_ROOT="src/sql/${LAYER}/release/${RELEASE_VERSION}"
  else
    SEARCH_ROOT="src/sql/${LAYER}/release"
  fi
  [ -d "$SEARCH_ROOT" ] || continue
  while IFS= read -r CHANGELOG; do
    SCHEMA=$(basename "$(dirname "$CHANGELOG")")
    VERSION_DIR=$(basename "$(dirname "$(dirname "$CHANGELOG")")") 
    PROPS_FILE="liquibase-${LAYER}-${VERSION_DIR}-${SCHEMA}.properties"
    printf '%s|%s|%s|%s|%s\n' "$LAYER" "$SCHEMA" "$VERSION_DIR" "$CHANGELOG" "$PROPS_FILE" >> "$CHANGELOG_INDEX"
  done < <(find "$SEARCH_ROOT" -type f -name changelog.xml | sort)
done

if [ ! -s "$CHANGELOG_INDEX" ]; then
  echo "No Liquibase changelog files found -- skipping properties generation."
else
  echo "Discovered Liquibase changelog files:"
  awk -F '|' '{print "  Layer=" $1 " Version=" $3 " Schema=" $2 " Changelog=" $4}' "$CHANGELOG_INDEX"
fi

# -- Generate a .properties file per changelog ----------------------
while IFS='|' read -r LAYER SCHEMA VERSION_DIR CHANGELOG PROPS_FILE; do
  # Catalog for this changelog: layerCatalogs["<layer>/<schema>"], else layerCatalogs["<layer>"], else catalogName (the one catalog used for everything before).
  LB_CATALOG=$(jq -r --arg env "${TARGET_ENV}" --arg l "$LAYER" --arg s "$SCHEMA" \
    '.[$env] | (.layerCatalogs["\($l)/\($s)"]? // .layerCatalogs[$l]? // .catalogName)' cicd/pipelines/liquibase_db_config.json)
  [ -n "$LB_CATALOG" ] && [ "$LB_CATALOG" != "null" ] || { echo "ERROR: no Liquibase catalog for layer '$LAYER' schema '$SCHEMA' in ${TARGET_ENV}: set catalogName or layerCatalogs in cicd/pipelines/liquibase_db_config.json"; exit 1; }
  echo "Liquibase catalog for $LAYER/$SCHEMA: $LB_CATALOG"
  sed \
    -e "s|%%%DB_URL%%%|$DB_URL|g" \
    -e "s|%%%warehousesId%%%|$WAREHOUSE_ID|g" \
    -e "s|%%%catalog%%%|$LB_CATALOG|g" \
    -e "s|%%%schema%%%|${SCHEMA}|g" \
    -e "s|%%%username%%%|token|g" \
    -e "s|%%%clientSecretValue%%%|${ACCESS_TOKEN}|g" \
    -e "s|%%%environment%%%|${TARGET_ENV}|g" \
    cicd/pipelines/liquibase_template.properties > "$PROPS_FILE"
  echo "Generated $PROPS_FILE for $CHANGELOG"
done < "$CHANGELOG_INDEX"
