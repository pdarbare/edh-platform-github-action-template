set -euo pipefail
export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"
ROLLBACK_CHANGESET="${LIQUIBASE_ROLLBACK_CHANGESET}"
[ -n "$ROLLBACK_CHANGESET" ] || { echo "ERROR: liquibase_rollback_changeset required."; exit 1; }
[ "${DRY_RUN}" != "true" ] || { echo "DRY RUN -- skipping."; exit 0; }
ROLLBACK_LAYER="${LIQUIBASE_ROLLBACK_LAYER}"
ROLLBACK_SCHEMA="${LIQUIBASE_ROLLBACK_SCHEMA}"
CHANGELOG_INDEX="tmp/liquibase-changelogs.tsv"
[ -s "$CHANGELOG_INDEX" ] || { echo "No Liquibase changelog files found - skipping rollback."; exit 0; }
FAILED=0
while IFS='|' read -r LAYER SCHEMA VERSION_DIR CHANGELOG PROPS_FILE; do
  [ -z "$ROLLBACK_LAYER"  ] || [ "$LAYER"  == "$ROLLBACK_LAYER"  ] || continue
  [ -z "$ROLLBACK_SCHEMA" ] || [ "$SCHEMA" == "$ROLLBACK_SCHEMA" ] || continue
  [ -f "$CHANGELOG" ] || continue
  TARGET_LINE=$(grep -n "id=\"${ROLLBACK_CHANGESET}\"" "$CHANGELOG" | head -1 | cut -d: -f1)
  [ -n "$TARGET_LINE" ] || { echo "Changeset ${ROLLBACK_CHANGESET} not found in $CHANGELOG - skipping."; continue; }
  AFTER_TARGET=$(awk "NR>$TARGET_LINE" "$CHANGELOG" | grep -c "<changeSet" || true)
  liquibase \
    --defaults-file="$PROPS_FILE" \
    --changelog-file="$CHANGELOG" rollbackCount "$AFTER_TARGET" || FAILED=1
done < "$CHANGELOG_INDEX"
[ "$FAILED" -eq 0 ] || { echo "One or more rollbacks failed."; exit 1; }
