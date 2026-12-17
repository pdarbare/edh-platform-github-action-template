set -euo pipefail
if [[ "${DEPLOY_FROM_BRANCH:-false}" != "true" || "${GITHUB_REF}" != "refs/heads/develop" ]]; then
  echo "Skipping requirements download."
  exit 0
fi
echo "=== Download Requirements ==="
REGION="${AWS_DEFAULT_REGION:-$AWS_REGION}"
if [ ! -f "requirements.json" ]; then
  echo "requirements.json not found - skipping dependency install."
  REQ_COUNT=0
else
  REQ_COUNT=$(jq 'length' requirements.json)
fi
echo "Requirements count: $REQ_COUNT"
if [ "$REQ_COUNT" -gt 0 ]; then
  FAILED=0
  for i in $(seq 0 $(( REQ_COUNT - 1 ))); do
    PKG=$(jq  -r ".[$i].packageName" requirements.json)
    VER=$(jq  -r ".[$i].version"     requirements.json)
    FILE=$(jq -r ".[$i].fileName"    requirements.json)
    DEST=$(jq -r ".[$i].destination" requirements.json)
    S3_URI="s3://${ARTIFACT_STORE_BUCKET}/${PKG}/${VER}/${FILE}"
    echo "[$i] $S3_URI -> $DEST"
    mkdir -p "$DEST"
    if ! aws s3 cp "$S3_URI" "$DEST" --region "$REGION"; then
      echo "ERROR: Failed to download $S3_URI"
      FAILED=1
      continue
    fi
    echo "  [OK] $FILE -> $DEST"
  done
  if [ "$FAILED" -eq 1 ]; then
    echo "One or more requirements could not be downloaded from S3."
    exit 1
  fi
  echo "All requirements downloaded successfully"
else
  echo "requirements.json is empty - skipping dependency install."
fi
