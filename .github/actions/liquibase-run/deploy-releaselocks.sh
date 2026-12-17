set -euo pipefail
export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"
[ "${DRY_RUN}" != "true" ] || { echo "DRY RUN -- skipping."; exit 0; }
CHANGELOG_INDEX="tmp/liquibase-changelogs.tsv"
[ -s "$CHANGELOG_INDEX" ] || { echo "No Liquibase changelog files found - skipping releaseLocks."; exit 0; }
FAILED=0
while IFS='|' read -r LAYER SCHEMA VERSION_DIR CHANGELOG PROPS_FILE; do
  [ -f "$CHANGELOG" ] || continue
  liquibase \
    --defaults-file="$PROPS_FILE" \
    --changelog-file="$CHANGELOG" releaseLocks || FAILED=1
done < "$CHANGELOG_INDEX"
[ "$FAILED" -eq 0 ] || { echo "One or more releaseLocks failed."; exit 1; }
