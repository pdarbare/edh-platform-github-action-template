APP_VERSION=$(grep '^APP_VERSION=' application.properties | cut -d'=' -f2 | tr -d '[:space:]')
echo "APP_VERSION read from application.properties: $APP_VERSION"
BRANCH_NAME="${GITHUB_HEAD_REF:-${GITHUB_REF_NAME}}"
echo "BRANCH_NAME=$BRANCH_NAME" >> "$GITHUB_ENV"
echo "APP_VERSION=$APP_VERSION"  >> "$GITHUB_ENV"
SHORT_SHA=$(echo "$GITHUB_SHA" | cut -c1-7)
echo "branch_name=$BRANCH_NAME" >> "$GITHUB_OUTPUT"
echo "app_version=$APP_VERSION"  >> "$GITHUB_OUTPUT"
echo "short_sha=$SHORT_SHA"      >> "$GITHUB_OUTPUT"
STG_CHAIN_DEPLOY=$(jq -r '.Shared.stg_chain_deploy // "yes"' cicd/pipelines/jobConfigs.json 2>/dev/null || echo "yes")
echo "stg_chain_deploy=${STG_CHAIN_DEPLOY}" >> "$GITHUB_OUTPUT"
echo "STG_CHAIN_DEPLOY : $STG_CHAIN_DEPLOY"
FRAMEWORK_BUILD=$(jq -r '.Shared.framework_build // "no"' cicd/pipelines/jobConfigs.json 2>/dev/null || echo "no")
echo "framework_build=${FRAMEWORK_BUILD}" >> "$GITHUB_OUTPUT"
echo "FRAMEWORK_BUILD : $FRAMEWORK_BUILD"
echo "ARTIFACT_STORE_BUCKET=${ARTIFACT_STORE_BUCKET:-edh-platform-dev-us-west-2-databricks-artifact-store}" >> "$GITHUB_ENV"
echo "AWS_DEFAULT_REGION=us-west-2" >> "$GITHUB_ENV"
if ! command -v terraform >/dev/null 2>&1; then
  echo "::error::Terraform is not installed on the runner image. Please add Terraform to the runner image."
  exit 1
fi
TERRAFORM_BIN="$(command -v terraform)"
terraform version
echo "DATABRICKS_TF_EXEC_PATH=$TERRAFORM_BIN" >> "$GITHUB_ENV"

DESTROY_DAB="${DESTROY_DAB:-false}"
SONAR_ONLY="${SONAR_ONLY:-false}"
CALLER_EVENT_NAME="${CALLER_EVENT_NAME:-}"
if [[ -z "$CALLER_EVENT_NAME" ]]; then
  CALLER_EVENT_NAME="${GITHUB_EVENT_NAME:-}"
fi
ASSET_TYPE="${ASSET_TYPE:-}"
LIQUIBASE_ACTION="${LIQUIBASE_ACTION:-skip}"

destroy_only=false
[[ "$DESTROY_DAB" == "true" ]] && destroy_only=true
sonar_only=false
[[ "$SONAR_ONLY" == "true" ]] && sonar_only=true

auth_event=false
if [[ "$CALLER_EVENT_NAME" == "push" || "$CALLER_EVENT_NAME" == "workflow_dispatch" ]]; then
  auth_event=true
fi
ci_event=false
if [[ "$auth_event" == true && "$destroy_only" == false && "$sonar_only" == false ]]; then
  ci_event=true
fi

is_feature=false
case "$GITHUB_REF" in
  refs/heads/feature/*|refs/heads/bugfix/*|refs/heads/hotfix/*) is_feature=true ;;
esac
is_develop=false
[[ "$GITHUB_REF" == "refs/heads/develop" ]] && is_develop=true
is_main=false
[[ "$GITHUB_REF" == "refs/heads/main" ]] && is_main=true
is_release=false
[[ "$GITHUB_REF" == refs/heads/release/* ]] && is_release=true
is_publish=false
if [[ "$is_develop" == true || "$is_main" == true || "$is_release" == true ]]; then
  is_publish=true
fi
is_pr=false
[[ "${GITHUB_EVENT_NAME:-}" == "pull_request" ]] && is_pr=true
is_caller_pr=false
[[ "$CALLER_EVENT_NAME" == "pull_request" ]] && is_caller_pr=true
is_databricks=false
[[ "$ASSET_TYPE" == "databricks" ]] && is_databricks=true

run_pr_policy=false
if [[ "$destroy_only" == false && "$sonar_only" == false && "$is_pr" == true ]]; then
  run_pr_policy=true
fi
run_validate_version=false
if [[ "$ci_event" == true && ( "$is_feature" == true || "$is_publish" == true ) ]]; then
  run_validate_version=true
fi
run_sonar=false
if [[ "$destroy_only" == false && ( "$sonar_only" == true || ( "$auth_event" == true && "$is_feature" == true ) ) ]]; then
  run_sonar=true
fi
run_job_validation=false
if [[ "$is_databricks" == true && "$destroy_only" == false && "$sonar_only" == false ]]; then
  if [[ "$is_pr" == true || "$is_caller_pr" == true || ( "$auth_event" == true && "$is_publish" == true ) ]]; then
    run_job_validation=true
  fi
fi
liquibase_event=false
if [[ "$auth_event" == true || "${GITHUB_EVENT_NAME:-}" == "workflow_dispatch" ]]; then
  liquibase_event=true
fi
run_liquibase=false
if [[ "$is_databricks" == true && "$destroy_only" == false && "$sonar_only" == false && "$liquibase_event" == true && "$is_feature" == true && -n "$LIQUIBASE_ACTION" && "$LIQUIBASE_ACTION" != "skip" ]]; then
  run_liquibase=true
fi

echo "destroy_only=$destroy_only" >> "$GITHUB_OUTPUT"
echo "sonar_only=$sonar_only" >> "$GITHUB_OUTPUT"
echo "auth_event=$auth_event" >> "$GITHUB_OUTPUT"
echo "ci_event=$ci_event" >> "$GITHUB_OUTPUT"
echo "is_feature=$is_feature" >> "$GITHUB_OUTPUT"
echo "is_publish=$is_publish" >> "$GITHUB_OUTPUT"
echo "is_develop=$is_develop" >> "$GITHUB_OUTPUT"
echo "is_main=$is_main" >> "$GITHUB_OUTPUT"
echo "is_release=$is_release" >> "$GITHUB_OUTPUT"
echo "is_databricks=$is_databricks" >> "$GITHUB_OUTPUT"
echo "run_pr_policy=$run_pr_policy" >> "$GITHUB_OUTPUT"
echo "run_validate_version=$run_validate_version" >> "$GITHUB_OUTPUT"
echo "run_sonar=$run_sonar" >> "$GITHUB_OUTPUT"
echo "run_job_validation=$run_job_validation" >> "$GITHUB_OUTPUT"
echo "run_liquibase=$run_liquibase" >> "$GITHUB_OUTPUT"
