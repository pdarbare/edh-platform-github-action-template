set -euo pipefail
if [[ "${DEPLOY_FROM_BRANCH:-false}" == "true" ]]; then
  echo "[Check 2]  SNAPSHOT deploy from branch -- skipping tag check."
  exit 0
fi
APP_TAG="${DEPLOY_TAG:-v${APP_SOURCE}}"

echo ""
echo "[Check 2] Tag existence check"
echo ""
echo "  APP_SOURCE     : $APP_SOURCE"
echo "  DEPLOY_VERSION : ${DEPLOY_VERSION:-$APP_SOURCE}"
echo "  APP_TAG        : $APP_TAG"

EXISTING_TAGS=$(git ls-remote --tags origin 2>/dev/null \
  | awk '{print $2}' \
  | sed 's|refs/tags/||' \
  | sed 's|\^{}||')

if ! echo "$EXISTING_TAGS" | grep -qx "$APP_TAG"; then
  echo "::error:: BUILD FAILED - Tag '$APP_TAG' does not exist on remote."
  echo "::error::   APP_SOURCE  : $APP_SOURCE"
  echo "::error::   APP_TAG     : $APP_TAG"
  echo "::error::   The tag must exist before deploying to any environment."
  echo "::error::   Please ensure the build pipeline has run and created the tag."
  echo "::error::   Recent available tags:"
  echo "$EXISTING_TAGS" | grep '^v' | sort -V | tail -10 | while read -r t; do
    echo "::error::     - $t"
  done
  exit 1
fi
echo "[Check 2]  Tag '$APP_TAG' exists on remote -- safe to proceed."
