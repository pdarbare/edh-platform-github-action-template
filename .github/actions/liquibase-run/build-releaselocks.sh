set -euo pipefail
export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"
CHANGELOG_INDEX="tmp/liquibase-changelogs.tsv"
[ -s "$CHANGELOG_INDEX" ] || { echo "No Liquibase changelog files found -- skipping releaselocks."; exit 0; }
FAILED=0
while IFS='|' read -r LAYER SCHEMA VERSION_DIR CHANGELOG PROPS_FILE; do
  [ -f "$CHANGELOG" ] || continue
  echo ""
  echo "============================================================"
  echo " Liquibase releaselocks: Layer=$LAYER  Version=$VERSION_DIR  Schema=$SCHEMA"
  echo " Changelog: $CHANGELOG"
  echo "============================================================"
  liquibase \
    --defaults-file="$PROPS_FILE" \
    --changelog-file="$CHANGELOG" releaseLocks || FAILED=1
done < "$CHANGELOG_INDEX"
[ "$FAILED" -eq 0 ] || { echo "::error::[FAILED] One or more releaseLocks failed."; exit 1; }
echo "Liquibase releaselocks completed successfully."
