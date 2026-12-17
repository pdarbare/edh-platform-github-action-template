set -euo pipefail
TARGET_ENV="${TARGET_ENV}"
TRIGGER_REF="${GITHUB_REF}"
TRIGGER_BRANCH="${TRIGGER_REF#refs/heads/}"

echo ""
echo "[Check 3] Version ceiling check against application.properties"
echo ""
echo "  Target Env     : $TARGET_ENV"
echo "  APP_SOURCE     : $APP_SOURCE"
echo "  Trigger Branch : $TRIGGER_BRANCH"

version_gte() {
  local v1="${1#v}" v2="${2#v}"
  v1="${v1%-SNAPSHOT}" ; v2="${v2%-SNAPSHOT}"
  IFS='.' read -ra A <<< "$v1"
  IFS='.' read -ra B <<< "$v2"
  local i
  for (( i=0; i<${#B[@]}; i++ )); do
    local a="${A[$i]:-0}" b="${B[$i]:-0}"
    if (( a < b )); then return 1; fi
    if (( a > b )); then return 0; fi
  done
  return 0
}

case "$TARGET_ENV" in
  dev)     READ_BRANCH="origin/develop"           ;;
  tst|stg) READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
  prd)     READ_BRANCH="origin/main"              ;;
  sbx)     READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
  *)       READ_BRANCH="origin/${TRIGGER_BRANCH}" ;;
esac

echo "  Reading from   : $READ_BRANCH"

BRANCH_APP_VERSION=$(git show "${READ_BRANCH}:application.properties" 2>/dev/null \
  | grep '^APP_VERSION=' \
  | cut -d'=' -f2 \
  | tr -d '[:space:]') || true

if [ -z "$BRANCH_APP_VERSION" ]; then
  echo "::error:: BUILD FAILED - Could not read APP_VERSION from '${READ_BRANCH}'."
  echo "::error::   Please ensure application.properties exists on branch: ${READ_BRANCH}"
  exit 1
fi

BRANCH_VERSION_CLEAN="${BRANCH_APP_VERSION%-SNAPSHOT}"

echo "  Branch APP_VERSION (raw)   : $BRANCH_APP_VERSION"
echo "  Branch APP_VERSION (clean) : $BRANCH_VERSION_CLEAN"
echo "  Deploy APP_SOURCE          : $APP_SOURCE"
echo ""

if ! version_gte "$BRANCH_VERSION_CLEAN" "$APP_SOURCE"; then
  echo "::error:: BUILD FAILED - Deploy version is HIGHER than application.properties version."
  echo "::error::   Target Env              : $TARGET_ENV"
  echo "::error::   Branch                  : $READ_BRANCH"
  echo "::error::   Branch APP_VERSION      : $BRANCH_APP_VERSION"
  echo "::error::   Deploy APP_SOURCE       : $APP_SOURCE"
  echo "::error::   Deploy version must be equal to or less than the branch APP_VERSION."
  echo "::error::   Please deploy a version <= $BRANCH_VERSION_CLEAN"
  exit 1
fi

echo "[Check 3]  Deploy version '$APP_SOURCE' is valid."
echo "           Branch APP_VERSION : $BRANCH_VERSION_CLEAN"
echo "           Deploy APP_SOURCE  : $APP_SOURCE"
echo "           $APP_SOURCE <= $BRANCH_VERSION_CLEAN "
