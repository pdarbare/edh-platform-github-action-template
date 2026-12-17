set -euo pipefail
TARGET="${TARGET_ENV}"
API="https://api.github.com/repos/${GITHUB_REPOSITORY}/actions"
JOB_RE='(^|/ )Deploy -> '

api_get() {
  curl -sS -f \
    -H "Authorization: Bearer ${GH_TOKEN}" \
    -H "Accept: application/vnd.github+json" \
    -H "X-GitHub-Api-Version: 2022-11-28" "$1"
}

# Start time of this run's own Deploy job (used to decide who was first)
MY_START=""
if MY_JOBS=$(api_get "${API}/runs/${GITHUB_RUN_ID}/jobs?per_page=100"); then
  MY_START=$(echo "$MY_JOBS" | jq -r --arg re "$JOB_RE" --arg env "$TARGET" '
    [.jobs[] | select(.status == "in_progress") | select(.name | test($re + $env + "$"; "i"))]
    | first | .started_at // empty')
fi
echo "Target env       : $TARGET"
echo "This run / start : ${GITHUB_RUN_ID} / ${MY_START:-unknown}"

# Prints one line per Deploy job (same env) that is running and started before this one.
# Returns 1 if the GitHub API cannot be queried.
find_running() {
  local runs ids id jobs
  runs=$(api_get "${API}/runs?status=in_progress&per_page=100") || return 1
  ids=$(echo "$runs" | jq -r --arg me "$GITHUB_RUN_ID" \
    '.workflow_runs[] | select((.id | tostring) != $me) | .id')
  for id in $ids; do
    jobs=$(api_get "${API}/runs/${id}/jobs?per_page=100") || return 1
    echo "$jobs" | jq -r --arg re "$JOB_RE" --arg env "$TARGET" \
      --arg mystart "$MY_START" --arg me "$GITHUB_RUN_ID" '
      .jobs[]
      | select(.status == "in_progress")
      | select(.name | test($re + $env + "$"; "i"))
      | select(
          if $mystart == "" then .run_id < ($me | tonumber)
          else (.started_at < $mystart or (.started_at == $mystart and .run_id < ($me | tonumber)))
          end)
      | "run \(.run_id) | \(.name) | started \(.started_at) | \(.html_url)"'
  done
}

WAIT_START=$(date +%s)
while true; do
  if ! RUNNING=$(find_running); then
    echo "::warning::Could not query GitHub for running deployments (does the token have 'actions: read'?) -- skipping the parallel deployment check."
    exit 0
  fi
  if [ -z "$RUNNING" ]; then
    echo "No other deployment to '${TARGET}' is running -- proceeding."
    exit 0
  fi

  ELAPSED=$(( $(date +%s) - WAIT_START ))
  echo "Another deployment to '${TARGET}' is already running:"
  echo "$RUNNING" | sed 's/^/  /'
  if [ "$ELAPSED" -ge "$PARALLEL_WAIT_MAX_SEC" ]; then
    echo "::error::Gave up after ${ELAPSED}s -- another deployment to '${TARGET}' is still running. Re-run this deploy once it has finished."
    exit 1
  fi
  echo "Waiting ${PARALLEL_POLL_SEC}s before checking again (waited ${ELAPSED}s of max ${PARALLEL_WAIT_MAX_SEC}s)..."
  sleep "$PARALLEL_POLL_SEC"
done
