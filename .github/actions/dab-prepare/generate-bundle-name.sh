WORKFLOW=$(jq -r '.Shared.workflow' cicd/pipelines/jobConfigs.json)
ARTIFACT_VERSION="${ARTIFACT_VERSION:-${APP_VERSION%-SNAPSHOT}}"
mkdir -p tmp
BUNDLE_NAME="${WORKFLOW}-dab-${ARTIFACT_VERSION}.zip"
echo "$BUNDLE_NAME" > tmp/bundleName.txt
echo "Bundle name generated: $BUNDLE_NAME"
echo "Artifact version: $ARTIFACT_VERSION"
echo "BUNDLE_NAME=$BUNDLE_NAME" >> "$GITHUB_ENV"
echo "ARTIFACT_VERSION=$ARTIFACT_VERSION" >> "$GITHUB_ENV"
