set -euo pipefail
echo "=== Version Code ==="
# Base tag (e.g. v1.0.0) is what every other step/deploy uses as app_source.
# Artifact tag is what gets published and tagged here:
#   develop / release/* -> v1.0.0-rc.N
#   main (from release) -> v1.0.0
#   main (from hotfix)  -> v1.0.0-fix.N
BASE_TAG="${APP_TAG}"
ARTIFACT_TAG="${ARTIFACT_TAG}"
echo "Base tag     : $BASE_TAG"
echo "Artifact tag : $ARTIFACT_TAG"

if git ls-remote --exit-code --tags origin "refs/tags/${ARTIFACT_TAG}" >/dev/null 2>&1; then
  echo "::warning::Tag '${ARTIFACT_TAG}' already exists on remote -- skipping tag creation."
  exit 0
fi

COMMIT_EMAIL=$(git log -1 --pretty=format:'%ae')
COMMIT_NAME=$(git log  -1 --pretty=format:'%an')
git config user.email "$COMMIT_EMAIL"
git config user.name  "$COMMIT_NAME"
git tag -a "$ARTIFACT_TAG" -m "Release ${ARTIFACT_TAG}"
git push origin "$ARTIFACT_TAG"
echo "Tag published: $ARTIFACT_TAG"
