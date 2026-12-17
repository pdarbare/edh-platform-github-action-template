set -euo pipefail
APP_SOURCE="${APP_SOURCE_INPUT}"
TARGET_ENV="${TARGET_ENV}"
TRIGGER_REF="${GITHUB_REF}"
TRIGGER_BRANCH="${TRIGGER_REF#refs/heads/}"

IS_SNAPSHOT_DEPLOY="false"
if [ -n "$APP_SOURCE" ]; then
  APP_SOURCE="${APP_SOURCE#v}"
  if [[ "$APP_SOURCE" == *-SNAPSHOT ]]; then IS_SNAPSHOT_DEPLOY="true"; fi
  APP_SOURCE="${APP_SOURCE%-SNAPSHOT}"
else
  case "$TARGET_ENV" in
    dev)     READ_BRANCH="origin/develop"           ;;
    tst|stg) READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
    prd)     READ_BRANCH="origin/main"              ;;
    sbx)     READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
    *)       READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
  esac
  APP_SOURCE=$(git show "${READ_BRANCH}:application.properties" 2>/dev/null \
    | grep '^APP_VERSION=' \
    | cut -d'=' -f2 \
    | tr -d '[:space:]') || true
  if [[ "$APP_SOURCE" == *-SNAPSHOT ]]; then IS_SNAPSHOT_DEPLOY="true"; fi
  APP_SOURCE="${APP_SOURCE%-SNAPSHOT}"
fi

if [[ "${ALLOW_SNAPSHOT:-false}" != "true" ]]; then
  IS_SNAPSHOT_DEPLOY="false"
fi

echo "APP_SOURCE=${APP_SOURCE}" >> "$GITHUB_ENV"
echo "DEPLOY_FROM_BRANCH=${IS_SNAPSHOT_DEPLOY}" >> "$GITHUB_ENV"
echo "Resolved APP_SOURCE: $APP_SOURCE  (deploy from branch checkout: $IS_SNAPSHOT_DEPLOY)"
