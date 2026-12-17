set -euo pipefail
INPUT_VERSION="${APP_SOURCE#v}"
TARGET_ENV="${TARGET_ENV}"
TRIGGER_BRANCH="${GITHUB_REF_NAME}"

# -- SNAPSHOT (develop -> dev): deploy the branch checkout -------------------
#    No tag is resolved, no tag is checked out and no artifact is downloaded.
if [[ "${DEPLOY_FROM_BRANCH:-false}" == "true" ]]; then
  if [[ ! "$INPUT_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    echo "::error::Invalid SNAPSHOT app_source '${INPUT_VERSION}-SNAPSHOT'. Expected X.Y.Z-SNAPSHOT."
    exit 1
  fi
  DEPLOY_VERSION="${INPUT_VERSION}-SNAPSHOT"
  echo "  SNAPSHOT version -- deploying the branch checkout (${TRIGGER_BRANCH}), no tag and no artifact"
  echo "  APP_SOURCE     : $INPUT_VERSION"
  echo "  DEPLOY_VERSION : $DEPLOY_VERSION"
  echo "APP_SOURCE=${INPUT_VERSION}"      >> "$GITHUB_ENV"
  echo "DEPLOY_VERSION=${DEPLOY_VERSION}" >> "$GITHUB_ENV"
  echo "deploy_version=${DEPLOY_VERSION}" >> "$GITHUB_OUTPUT"
  echo "deploy_tag="                      >> "$GITHUB_OUTPUT"
  exit 0
fi

# Tag scheme:
#   vX.Y.Z-rc.N   release candidate (built from develop / release/*)
#   vX.Y.Z        final release     (main, merged from release/*)
#   vX.Y.Z-fix.N  hotfix            (main, merged from hotfix/*)
#   X.Y.Z-fix.0   is NOT a tag: it means the final release vX.Y.Z
#   X.Y.Z-rc.N    is NOT allowed from main / for prd (release candidates never go to production)
if [[ "$INPUT_VERSION" =~ ^([0-9]+\.[0-9]+\.[0-9]+)-(rc|fix)\.([0-9]+)$ ]]; then
  BASE_VERSION="${BASH_REMATCH[1]}"
  VERSION_KIND="${BASH_REMATCH[2]}"
  VERSION_N=$((10#${BASH_REMATCH[3]}))

  # -- rc tags are never deployed from main / to prd ------------------
  if [[ "$VERSION_KIND" == "rc" && ( "$TRIGGER_BRANCH" == "main" || "$TARGET_ENV" == "prd" ) ]]; then
    echo "::error::[FAILED] DEPLOY FAILED - release candidate '${INPUT_VERSION}' cannot be deployed from main / to prd."
    echo "::error::   Trigger Branch : $TRIGGER_BRANCH"
    echo "::error::   Target Env     : $TARGET_ENV"
    echo "::error::   app_source     : $INPUT_VERSION"
    echo "::error::   Use ${BASE_VERSION} (final release) or ${BASE_VERSION}-fix.N (hotfix) instead."
    exit 1
  fi

  if [[ "$VERSION_KIND" == "fix" && "$VERSION_N" -eq 0 ]]; then
    # -- X.Y.Z-fix.0 -> the final release vX.Y.Z --------------------------
    DEPLOY_VERSION="$BASE_VERSION"
    echo "  '${INPUT_VERSION}' means the final release -- using v${DEPLOY_VERSION}"
  else
    # -- Explicit rc/fix version (e.g. 1.0.0-rc.2) -> deploy exactly this version --
    DEPLOY_VERSION="$INPUT_VERSION"
    echo "  Explicit ${VERSION_KIND} version provided -- pinning to exactly v${DEPLOY_VERSION}"
  fi
elif [[ "$INPUT_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  # -- Base version (e.g. 1.0.0) -> resolve the latest tag for the trigger branch --
  #    main (or prd)       -> vX.Y.Z, then the latest vX.Y.Z-fix.N once any exist
  #    develop / release/* -> latest vX.Y.Z-rc.N, else vX.Y.Z
  BASE_VERSION="$INPUT_VERSION"
  if [[ "$TRIGGER_BRANCH" == "main" || "$TARGET_ENV" == "prd" ]]; then KIND="fix"; else KIND="rc"; fi
  PREFIX="v${BASE_VERSION}-${KIND}."
  LATEST_N=$(git ls-remote --tags origin 2>/dev/null \
    | awk '{print $2}' \
    | sed -e 's|refs/tags/||' -e 's|\^{}||' \
    | awk -v p="$PREFIX" 'index($0, p) == 1 { s = substr($0, length(p) + 1); if (s ~ /^[0-9]+$/) print s }' \
    | sort -n | uniq | tail -1) || true

  if [ -n "${LATEST_N:-}" ]; then
    DEPLOY_VERSION="${BASE_VERSION}-${KIND}.${LATEST_N}"
    echo "  Found ${KIND} tags for v${BASE_VERSION} -- latest is v${DEPLOY_VERSION}"
  else
    DEPLOY_VERSION="$BASE_VERSION"
    echo "  No ${KIND} tags for v${BASE_VERSION} -- using base version v${DEPLOY_VERSION}"
  fi
else
  echo "::error::Invalid app_source '${INPUT_VERSION}'. Expected X.Y.Z, X.Y.Z-rc.N or X.Y.Z-fix.N."
  exit 1
fi

# Every other step (branch/ceiling checks, Liquibase, databricks.yml)
# keeps using the base version; only tag checkout + artifact use DEPLOY_VERSION.
APP_SOURCE="$BASE_VERSION"
echo "APP_SOURCE=${APP_SOURCE}" >> "$GITHUB_ENV"

echo "  APP_SOURCE     : $APP_SOURCE"
echo "  DEPLOY_VERSION : $DEPLOY_VERSION"
echo "  DEPLOY_TAG     : v${DEPLOY_VERSION}"
echo "DEPLOY_VERSION=${DEPLOY_VERSION}"   >> "$GITHUB_ENV"
echo "DEPLOY_TAG=v${DEPLOY_VERSION}"      >> "$GITHUB_ENV"
echo "deploy_version=${DEPLOY_VERSION}"   >> "$GITHUB_OUTPUT"
echo "deploy_tag=v${DEPLOY_VERSION}"      >> "$GITHUB_OUTPUT"
