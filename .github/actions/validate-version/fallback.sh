# Used when validate-version is called without running the branch/version checks.
# Writes SNAPSHOT and version fallbacks so later steps still receive app_version, tags, and flags.
IS_SNAPSHOT="${VALIDATE_IS_SNAPSHOT:-}"
TAG_EXISTS="${VALIDATE_TAG_EXISTS:-}"
APP_VERSION_BASE="${VALIDATE_APP_VERSION:-}"
APP_TAG_BASE="${VALIDATE_APP_TAG:-}"
ARTIFACT_VERSION="${VALIDATE_ARTIFACT_VERSION:-}"
ARTIFACT_TAG="${VALIDATE_ARTIFACT_TAG:-}"

if [[ -z "$IS_SNAPSHOT" ]]; then
  if [[ "${APP_VERSION:-}" =~ -SNAPSHOT$ ]]; then
    IS_SNAPSHOT="true"
  else
    IS_SNAPSHOT="false"
  fi
fi
if [[ -z "$TAG_EXISTS" ]]; then
  TAG_EXISTS="false"
fi
if [[ -z "$APP_VERSION_BASE" ]]; then
  APP_VERSION_BASE="${APP_VERSION%-SNAPSHOT}"
fi
if [[ -z "$APP_TAG_BASE" ]]; then
  APP_TAG_BASE="v${APP_VERSION_BASE}"
fi
if [[ -z "$ARTIFACT_VERSION" ]]; then
  ARTIFACT_VERSION="$APP_VERSION_BASE"
fi
if [[ -z "$ARTIFACT_TAG" ]]; then
  ARTIFACT_TAG="v${ARTIFACT_VERSION}"
fi

echo "app_version=${APP_VERSION_BASE}"      >> "$GITHUB_OUTPUT"
echo "app_tag=${APP_TAG_BASE}"              >> "$GITHUB_OUTPUT"
echo "artifact_version=${ARTIFACT_VERSION}" >> "$GITHUB_OUTPUT"
echo "artifact_tag=${ARTIFACT_TAG}"         >> "$GITHUB_OUTPUT"
echo "is_snapshot=${IS_SNAPSHOT}"           >> "$GITHUB_OUTPUT"
echo "tag_exists=${TAG_EXISTS}"             >> "$GITHUB_OUTPUT"
echo "has_release_branches=false"           >> "$GITHUB_OUTPUT"
echo "APP_VERSION_BASE=${APP_VERSION_BASE}" >> "$GITHUB_ENV"
echo "APP_TAG_BASE=${APP_TAG_BASE}"         >> "$GITHUB_ENV"
echo "ARTIFACT_VERSION=${ARTIFACT_VERSION}" >> "$GITHUB_ENV"
echo "ARTIFACT_TAG=${ARTIFACT_TAG}"         >> "$GITHUB_ENV"
echo "Version is SNAPSHOT : $IS_SNAPSHOT"
echo "Tag already exists  : $TAG_EXISTS"
echo "App version         : $APP_VERSION_BASE"
echo "App tag             : $APP_TAG_BASE"
echo "Artifact version    : $ARTIFACT_VERSION"
echo "Artifact tag        : $ARTIFACT_TAG"
