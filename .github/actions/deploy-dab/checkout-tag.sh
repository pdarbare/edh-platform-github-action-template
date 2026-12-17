set -euo pipefail
if [[ "${DEPLOY_FROM_BRANCH:-false}" == "true" ]]; then
  echo "SNAPSHOT deploy from branch -- skipping tag checkout."
  exit 0
fi

APP_TAG="${DEPLOY_TAG}"

echo ""
echo "  Checkout Tag"
echo "  APP_SOURCE     : $APP_SOURCE"
echo "  DEPLOY_VERSION : $DEPLOY_VERSION"
echo "  APP_TAG        : $APP_TAG"
echo ""

echo "  Fetching tags from remote..."
git fetch --tags --force origin

if ! git tag --list | grep -qx "$APP_TAG"; then
  echo "::error:: Tag '$APP_TAG' not found after fetch."
  echo "::error::   APP_SOURCE : $APP_SOURCE"
  echo "::error::   APP_TAG    : $APP_TAG"
  echo "::error::   Available tags:"
  git tag --list | grep '^v' | sort -V | tail -10 | while read -r t; do
    echo "::error::     - $t"
  done
  exit 1
fi

echo "  Tag '$APP_TAG' found -- checking out..."
git checkout "tags/${APP_TAG}"

echo ""
echo "   Checkout details "
echo "  Tag        : $APP_TAG"
echo "  Commit SHA : $(git rev-parse HEAD)"
echo "  Commit msg : $(git log -1 --pretty=format:'%s')"
echo "  Commit date: $(git log -1 --pretty=format:'%ci')"
echo "  Author     : $(git log -1 --pretty=format:'%an <%ae>')"
echo "  "
echo ""
echo "   Successfully checked out tag '$APP_TAG'"
