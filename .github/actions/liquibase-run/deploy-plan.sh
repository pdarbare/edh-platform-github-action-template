set -euo pipefail
export JAVA_OPTS="--add-opens=java.base/java.nio=ALL-UNNAMED"
echo "=== Liquibase Plan (status + update-sql) ==="
CHANGELOG_INDEX="tmp/liquibase-changelogs.tsv"
[ -s "$CHANGELOG_INDEX" ] || { echo "No Liquibase changelog files found - skipping plan."; exit 0; }
PENDING_TOTAL=0
while IFS='|' read -r LAYER SCHEMA VERSION_DIR CHANGELOG PROPS_FILE; do
  [ -f "$CHANGELOG" ] || { echo "No changelog for ${LAYER}/${VERSION_DIR}/${SCHEMA} - skipping."; continue; }
  echo ""
  echo "============================================================"
  echo " Layer: $LAYER  Version: $VERSION_DIR  Schema: $SCHEMA"
  echo " Changelog: $CHANGELOG"
  echo "============================================================"
  echo "--- Pending changesets (status) ---"
  STATUS_OUT=$(liquibase \
    --defaults-file="$PROPS_FILE" \
    --changelog-file="$CHANGELOG" \
    status --verbose 2>&1 || true)
  echo "$STATUS_OUT"
  if echo "$STATUS_OUT" | grep -q 'is up to date'; then
    echo "  -> No pending changesets for ${LAYER}/${VERSION_DIR}/${SCHEMA}"
  else
    PENDING_TOTAL=$((PENDING_TOTAL + 1))
    echo "--- SQL preview (update-sql) ---"
    liquibase \
      --defaults-file="$PROPS_FILE" \
      --changelog-file="$CHANGELOG" \
      update-sql 2>&1 || true
  fi
done < "$CHANGELOG_INDEX"
echo ""
echo "=== Liquibase plan complete. Review SQL above before approving. ==="
