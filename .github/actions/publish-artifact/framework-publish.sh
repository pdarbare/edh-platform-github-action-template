set -e
set -x
BASE_S3_URI="s3://${BUCKET_NAME}"
NOTEBOOK_DIR="src/notebooks/"
# Framework name comes from jobConfigs.json (e.g. edh_dbx_framework)
FRAMEWORK_NAME=$(jq -er '.Shared.framework_name' cicd/pipelines/jobConfigs.json)
echo "FRAMEWORK_NAME: $FRAMEWORK_NAME"
## Wheel
WHEEL_FILE_NAME="${FRAMEWORK_NAME}-${APP_VERSION}-py3-none-any.whl"
WHEEL_PATH="dist/${WHEEL_FILE_NAME}"
WHEEL_S3_URI="${BASE_S3_URI}/${FRAMEWORK_NAME}/${APP_VERSION}/${WHEEL_FILE_NAME}"
aws s3 cp "$WHEEL_PATH" "$WHEEL_S3_URI"
## Notebooks
# Loop through notebook files and publish each
for notebook in ${NOTEBOOK_DIR}*.ipynb; do
  if [[ -f "$notebook" ]]; then
    notebook_name=$(basename "$notebook")
    echo "Publishing $notebook_name"
    PIPELINE_PATH="$notebook"
    PIPELINE_S3_URI="${BASE_S3_URI}/generic_pipeline/${APP_VERSION}/${notebook_name}"
    aws s3 cp "$PIPELINE_PATH" "$PIPELINE_S3_URI"
  fi
done
## Smoke Test DAB
SMOKE_TEST_DAB_NAME="framework-validation-dab-${APP_VERSION}.zip"
SMOKE_TEST_DAB_PATH="tests/smoke_tests/tmp/${SMOKE_TEST_DAB_NAME}"
SMOKE_TEST_DAB_S3_URI="${BASE_S3_URI}/${FRAMEWORK_NAME}/${APP_VERSION}/${SMOKE_TEST_DAB_NAME}"
if [[ -f "$SMOKE_TEST_DAB_PATH" ]]; then
  echo "Publishing smoke test DAB: $SMOKE_TEST_DAB_NAME"
  aws s3 cp "$SMOKE_TEST_DAB_PATH" "$SMOKE_TEST_DAB_S3_URI"
else
  echo "::warning::Smoke test DAB not found at ${SMOKE_TEST_DAB_PATH} -- skipping publish."
fi
set +x
echo "s3_uri=${BASE_S3_URI}/${FRAMEWORK_NAME}/${APP_VERSION}/" >> "$GITHUB_OUTPUT"
