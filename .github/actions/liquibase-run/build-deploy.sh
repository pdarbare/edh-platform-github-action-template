set -euo pipefail
export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"
CHANGELOG_INDEX="tmp/liquibase-changelogs.tsv"
[ -s "$CHANGELOG_INDEX" ] || { echo "No Liquibase changelog files found -- skipping deploy."; exit 0; }
FAILED=0
while IFS='|' read -r LAYER SCHEMA VERSION_DIR CHANGELOG PROPS_FILE; do
  [ -f "$CHANGELOG" ] || { echo "No changelog for ${LAYER}/${VERSION_DIR}/${SCHEMA} -- skipping."; continue; }
  echo ""
  echo "============================================================"
  echo " Liquibase deploy: Layer=$LAYER  Version=$VERSION_DIR  Schema=$SCHEMA"
  echo " Changelog: $CHANGELOG"
  echo "============================================================"
  liquibase \
    --defaults-file="$PROPS_FILE" \
    --changelog-file="$CHANGELOG" update || FAILED=1
done < "$CHANGELOG_INDEX"
[ "$FAILED" -eq 0 ] || { echo "::error::[FAILED] One or more Liquibase migrations failed."; exit 1; }
echo "All Liquibase migrations completed successfully."
