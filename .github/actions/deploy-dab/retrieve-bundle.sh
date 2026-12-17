set -euo pipefail
if [[ "${DEPLOY_FROM_BRANCH:-false}" == "true" ]]; then
  echo "SNAPSHOT deploy from branch -- skipping bundle retrieve."
  exit 0
fi
BUNDLE_NAME="${WORKFLOW}-dab-${DEPLOY_VERSION}.zip"
[ -n "${BUNDLE_NAME:-}" ] || { echo "ERROR: could not resolve bundle name"; exit 1; }
S3_URI="s3://${ARTIFACT_STORE_BUCKET}/${DOMAIN}/${WORKFLOW}/${BUNDLE_NAME}"
echo "Downloading: $S3_URI"
mkdir -p tmp
aws s3 cp "$S3_URI" "tmp/${BUNDLE_NAME}" --region "$AWS_REGION"
unzip -o "tmp/${BUNDLE_NAME}"
rm "tmp/${BUNDLE_NAME}"
echo "Bundle extracted: $BUNDLE_NAME"
