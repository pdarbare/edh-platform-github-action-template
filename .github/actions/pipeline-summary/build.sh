APP_VERSION_SHOWN="${APP_VERSION_OUT:-${APP_VERSION:-n/a}}"
APP_TAG_SHOWN="${APP_TAG_OUT:-n/a}"
ARTIFACT_VER_SHOWN="${ARTIFACT_VER_OUT:-$APP_VERSION_SHOWN}"
ARTIFACT_TAG_SHOWN="${ARTIFACT_TAG_OUT:-$APP_TAG_SHOWN}"
BRANCH_SHOWN="${BRANCH_NAME:-${GITHUB_HEAD_REF:-$GITHUB_REF_NAME}}"
BUNDLE_SHOWN="${BUNDLE_NAME:-n/a}"
result() {
  case "${1:-}" in
    success) echo "done"    ;;
    failure) echo "FAILED"  ;;
    ""|skipped) echo "skipped" ;;
    *)       echo "$1"      ;;
  esac
}
BUILD_RESULT=$(result "$BUILD_OUTCOME")
PUBLISH_RESULT=$(result "$PUBLISH_OUTCOME")
TAG_RESULT=$(result "$TAG_OUTCOME")
NOTE=""
if [[ "$SONAR_ONLY" == "true" ]]; then
  NOTE="sonar_only run -- build/publish/tag not applicable"
elif [[ "$IS_SNAPSHOT_OUT" == "true" ]]; then
  NOTE="SNAPSHOT version -- nothing published or tagged"
elif [[ "$TAG_EXISTS_OUT" == "true" ]]; then
  NOTE="tag ${ARTIFACT_TAG_SHOWN} already points to this commit -- nothing published or tagged"
elif [[ "$ARTIFACT_TAG_SHOWN" != "$APP_TAG_SHOWN" && "$APP_TAG_SHOWN" != "n/a" ]]; then
  NOTE="publishing ${ARTIFACT_TAG_SHOWN} for base version ${APP_TAG_SHOWN}"
fi
echo ""
echo "=================================================================="
echo "  ${ASSET_TYPE} Build Pipeline -- Summary"
echo "=================================================================="
echo "  Status           : $JOB_STATUS"
echo "  Target Env       : $TARGET_ENV"
echo "  Branch           : $BRANCH_SHOWN"
echo "  Event            : $EVENT_NAME"
echo "  Commit           : ${SHORT_SHA_OUT:-${GITHUB_SHA::7}}"
echo "  App Version      : $APP_VERSION_SHOWN"
echo "  Artifact Tag     : $ARTIFACT_TAG_SHOWN"
echo "  Build Artifacts  : $BUILD_RESULT"
echo "  Publish Artifact : $PUBLISH_RESULT  ($BUNDLE_SHOWN)"
echo "  Version Tag      : $TAG_RESULT"
[[ -z "$NOTE" ]] || echo "  Note             : $NOTE"
echo "  Run URL          : $RUN_URL"
{
  echo "## ${ASSET_TYPE} Build Pipeline -- Summary"
  echo ""
  echo "| Item | Value |"
  echo "|---|---|"
  echo "| Status | $JOB_STATUS |"
  echo "| Target Env | $TARGET_ENV |"
  echo "| Branch | $BRANCH_SHOWN |"
  echo "| App Version | $APP_VERSION_SHOWN |"
  echo "| Artifact Tag | $ARTIFACT_TAG_SHOWN |"
  echo "| Build Artifacts | $BUILD_RESULT |"
  echo "| Publish Artifact | $PUBLISH_RESULT ($BUNDLE_SHOWN) |"
  echo "| Version Tag | $TAG_RESULT |"
  [[ -z "$NOTE" ]] || echo "| Note | $NOTE |"
  echo "| Run | [$GITHUB_RUN_ID]($RUN_URL) |"
} >> "$GITHUB_STEP_SUMMARY"
