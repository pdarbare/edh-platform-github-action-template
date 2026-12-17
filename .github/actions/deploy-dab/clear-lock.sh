set -euo pipefail
TARGET="${TARGET_ENV}"
[ "${DRY_RUN}" != "true" ] || { echo "DRY RUN -- skipping lock check."; exit 0; }

VALIDATE_JSON=$(databricks bundle validate -t "$TARGET" -o json)
STATE_PATH=$(echo "$VALIDATE_JSON" | jq -r '.workspace.state_path // empty')
if [ -z "$STATE_PATH" ]; then
  ROOT_PATH=$(echo "$VALIDATE_JSON" | jq -r '.workspace.root_path // empty')
  [ -n "$ROOT_PATH" ] || { echo "::error::Could not resolve workspace.state_path or root_path."; exit 1; }
  STATE_PATH="${ROOT_PATH}/state"
fi
LOCK_FILE="${STATE_PATH}/deploy.lock"
echo "Lock file path : $LOCK_FILE"

# Returns 0 and sets LOCK_JSON if the lock exists, 1 if it does not.
# Any other error (auth, network) fails the step instead of being read as "no lock".
check_lock() {
  local out rc=0
  out=$(databricks workspace get-status "$LOCK_FILE" -o json -t "$TARGET" 2>&1) || rc=$?
  if [ "$rc" -eq 0 ]; then LOCK_JSON="$out"; return 0; fi
  if echo "$out" | grep -qiE "doesn.?t exist|does not exist|RESOURCE_DOES_NOT_EXIST|not found|no such file"; then return 1; fi
  echo "::error::Could not check $LOCK_FILE: $out"
  exit 1
}

if ! check_lock; then
  echo "No deploy.lock found -- proceeding with deploy."
  exit 0
fi

# created_at / modified_at are epoch milliseconds
LOCK_MS=$(echo "$LOCK_JSON" | jq -r '((.created_at // .modified_at // 0) | floor)')
LOCK_TS=$(( LOCK_MS / 1000 ))
NOW=$(date +%s)
if [ "$LOCK_TS" -le 0 ]; then
  echo "::warning::deploy.lock has no timestamp -- treating it as recent."
  AGE=0
else
  AGE=$(( NOW - LOCK_TS ))
  echo "deploy.lock created : $(date -u -d "@${LOCK_TS}" '+%Y-%m-%d %H:%M:%S UTC')"
fi
echo "Current time        : $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
echo "Lock age            : ${AGE}s (stale after ${LOCK_MAX_AGE_SEC}s)"

if [ "$AGE" -gt "$LOCK_MAX_AGE_SEC" ]; then
  echo "Lock is older than ${LOCK_MAX_AGE_SEC}s -- treating it as stale and deleting it."
  databricks workspace delete "$LOCK_FILE" -t "$TARGET"
  echo "deploy.lock deleted."
  exit 0
fi

WAIT_SEC=$(( LOCK_MAX_AGE_SEC - AGE + 1 ))
echo "Lock is recent -- another deploy may be running. Waiting ${WAIT_SEC}s until the lock is ${LOCK_MAX_AGE_SEC}s old..."
sleep "$WAIT_SEC"

if check_lock; then
  echo "deploy.lock still present after ${LOCK_MAX_AGE_SEC}s -- deleting it."
  databricks workspace delete "$LOCK_FILE" -t "$TARGET"
  echo "deploy.lock deleted."
else
  echo "deploy.lock was released -- proceeding with deploy."
fi
