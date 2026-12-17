set -euo pipefail
export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"
ROLLBACK_CHANGESET="${LIQUIBASE_ROLLBACK_CHANGESET}"
[ -n "$ROLLBACK_CHANGESET" ] || { echo "::error::[FAILED] liquibase_rollback_changeset is required when liquibase_action=rollback."; exit 1; }
ROLLBACK_LAYER="${LIQUIBASE_ROLLBACK_LAYER}"
ROLLBACK_SCHEMA="${LIQUIBASE_ROLLBACK_SCHEMA}"
CHANGELOG_INDEX="tmp/liquibase-changelogs.tsv"
[ -s "$CHANGELOG_INDEX" ] || { echo "No Liquibase changelog files found -- skipping rollback."; exit 0; }
echo "Rolling back to changeset : $ROLLBACK_CHANGESET"
echo "Layer filter              : ${ROLLBACK_LAYER:-ALL}"
echo "Schema filter             : ${ROLLBACK_SCHEMA:-ALL}"
FAILED=0
while IFS='|' read -r LAYER SCHEMA VERSION_DIR CHANGELOG PROPS_FILE; do
  [ -z "$ROLLBACK_LAYER"  ] || [ "$LAYER"  == "$ROLLBACK_LAYER"  ] || continue
  [ -z "$ROLLBACK_SCHEMA" ] || [ "$SCHEMA" == "$ROLLBACK_SCHEMA" ] || continue
  [ -f "$CHANGELOG" ] || continue
  TARGET_LINE=$(grep -n "id=\"${ROLLBACK_CHANGESET}\"" "$CHANGELOG" | head -1 | cut -d: -f1)
  if [ -z "$TARGET_LINE" ]; then
    echo "Changeset '${ROLLBACK_CHANGESET}' not found in $CHANGELOG -- skipping."
    continue
  fi
  AFTER_TARGET=$(awk "NR>$TARGET_LINE" "$CHANGELOG" | grep -c "<changeSet" || true)
  echo ""
  echo "============================================================"
  echo " Liquibase rollback: Layer=$LAYER  Version=$VERSION_DIR  Schema=$SCHEMA"
  echo " Changelog         : $CHANGELOG"
  echo " Changeset target  : $ROLLBACK_CHANGESET (line $TARGET_LINE)"
  echo " Changesets after  : $AFTER_TARGET (will be rolled back)"
  echo "============================================================"
  liquibase \
    --defaults-file="$PROPS_FILE" \
    --changelog-file="$CHANGELOG" rollbackCount "$AFTER_TARGET" || FAILED=1
done < "$CHANGELOG_INDEX"
[ "$FAILED" -eq 0 ] || { echo "::error::[FAILED] One or more Liquibase rollbacks failed."; exit 1; }
echo "Liquibase rollback completed successfully."
