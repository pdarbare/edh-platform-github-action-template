set -euo pipefail
TARGET_ENV="${TARGET_ENV}"
TRIGGER_REF="${GITHUB_REF}"
TRIGGER_BRANCH="${TRIGGER_REF#refs/heads/}"

echo ""
echo "[Check 1] Trigger branch vs target environment"
echo ""
echo "  Target Env     : $TARGET_ENV"
echo "  Trigger Branch : $TRIGGER_BRANCH"
echo "  APP_SOURCE     : $APP_SOURCE"
echo ""
echo "  Policy:"
echo "    dev -> must trigger from : develop"
echo "    tst -> must trigger from : release/*"
echo "    stg -> must trigger from : release/*"
echo "    prd -> must trigger from : main"
echo "    sbx -> no restriction"
echo ""

case "$TARGET_ENV" in

  dev)
    if [[ "$TRIGGER_BRANCH" != "develop" ]]; then
      echo "::error:: BUILD FAILED - Wrong trigger branch for DEV deployment."
      echo "::error::   Target Env     : $TARGET_ENV"
      echo "::error::   Trigger Branch : $TRIGGER_BRANCH"
      echo "::error::   Expected       : develop"
      echo "::error::   DEV deployments must be triggered from the 'develop' branch."
      exit 1
    fi
    echo "[Check 1]  DEV -- trigger branch is 'develop' "
    ;;

  tst|stg)
    if [[ ! "$TRIGGER_BRANCH" =~ ^release/ ]]; then
      echo "::error:: BUILD FAILED - Wrong trigger branch for $TARGET_ENV deployment."
      echo "::error::   Target Env     : $TARGET_ENV"
      echo "::error::   Trigger Branch : $TRIGGER_BRANCH"
      echo "::error::   Expected       : release/*"
      echo "::error::   $TARGET_ENV deployments must be triggered from a 'release/*' branch."
      echo "::error::   Example        : release/v1.2.0"
      exit 1
    fi

    APP_MAJOR=$(echo "$APP_SOURCE" | cut -d'.' -f1)
    APP_MINOR=$(echo "$APP_SOURCE" | cut -d'.' -f2)
    BRANCH_VERSION=$(echo "$TRIGGER_BRANCH" | sed 's|release/v||')
    BRANCH_MAJOR=$(echo "$BRANCH_VERSION"   | cut -d'.' -f1)
    BRANCH_MINOR=$(echo "$BRANCH_VERSION"   | cut -d'.' -f2)

    echo "[Check 1] Release branch version : ${BRANCH_MAJOR}.${BRANCH_MINOR}"
    echo "[Check 1] APP_SOURCE major.minor : ${APP_MAJOR}.${APP_MINOR}"

    if [[ "$BRANCH_MAJOR" != "$APP_MAJOR" || "$BRANCH_MINOR" != "$APP_MINOR" ]]; then
      echo "::error:: BUILD FAILED - Release branch version does not match APP_SOURCE."
      echo "::error::   Target Env             : $TARGET_ENV"
      echo "::error::   Trigger Branch         : $TRIGGER_BRANCH"
      echo "::error::   Branch major.minor     : ${BRANCH_MAJOR}.${BRANCH_MINOR}"
      echo "::error::   APP_SOURCE             : $APP_SOURCE"
      echo "::error::   APP_SOURCE major.minor : ${APP_MAJOR}.${APP_MINOR}"
      echo "::error::   The release branch major.minor must match the APP_SOURCE version."
      echo "::error::   Expected branch        : release/v${APP_MAJOR}.${APP_MINOR}.x"
      exit 1
    fi
    echo "[Check 1]  $TARGET_ENV -- trigger branch '$TRIGGER_BRANCH' matches APP_SOURCE '${APP_MAJOR}.${APP_MINOR}.x' "
    ;;

  prd)
    if [[ "$TRIGGER_BRANCH" != "main" ]]; then
      echo "::error:: BUILD FAILED - Wrong trigger branch for PRD deployment."
      echo "::error::   Target Env     : $TARGET_ENV"
      echo "::error::   Trigger Branch : $TRIGGER_BRANCH"
      echo "::error::   Expected       : main"
      echo "::error::   PRD deployments must be triggered from the 'main' branch."
      exit 1
    fi
    echo "[Check 1]  PRD -- trigger branch is 'main' "
    ;;

  sbx)
    echo "[Check 1]  SBX -- no branch restriction applied."
    ;;

  *)
    echo "[Check 1]   Unknown environment '$TARGET_ENV' -- skipping branch check."
    ;;
esac

echo ""
echo "[Check 1]  Trigger branch validation passed."
echo "   Target Env     : $TARGET_ENV"
echo "   Trigger Branch : $TRIGGER_BRANCH"
