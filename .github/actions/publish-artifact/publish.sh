set -euo pipefail
echo "=== Publish Artifacts ==="
BUNDLE_NAME=$(cat tmp/bundleName.txt | tr -d '[:space:]')
BUNDLE_PATH="tmp/$BUNDLE_NAME"
WORKFLOW=$(jq -r '.Shared.workflow' cicd/pipelines/jobConfigs.json)
DOMAIN=$(jq -r '.Shared.domain'    cicd/pipelines/jobConfigs.json)
ARTIFACT_TAG="${ARTIFACT_TAG}"
echo "Bundle   : $BUNDLE_NAME"
echo "Workflow : $WORKFLOW"
echo "Domain   : $DOMAIN"
echo "Branch   : $BRANCH_NAME"
echo "Tag      : $ARTIFACT_TAG"
S3_BASE="s3://${ARTIFACT_STORE_BUCKET}/${DOMAIN}/${WORKFLOW}"
aws s3 cp "$BUNDLE_PATH" "${S3_BASE}/${BUNDLE_NAME}" --region "$AWS_REGION"
echo "Published artifact: $BUNDLE_NAME"
rm -rf "$BUNDLE_PATH"
