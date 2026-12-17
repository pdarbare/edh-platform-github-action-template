set -euo pipefail
HEAD="${PR_HEAD:-}"
BASE="${PR_BASE:-}"
echo "PR from '$HEAD' -> '$BASE'"
if [[ "$BASE" == "main" ]]; then
  if [[ "$HEAD" =~ ^release/ || "$HEAD" =~ ^hotfix/ ]]; then
    echo "OK: Policy satisfied -- $HEAD -> main is allowed."
  else
    echo "::error::[FAILED] Blocked: Only release/* or hotfix/* branches may merge into main."
    echo "::error::   Got: '$HEAD' -> 'main'"
    exit 1
  fi
fi
if [[ "$BASE" == "develop" ]]; then
  if [[ "$HEAD" =~ ^feature/ || "$HEAD" =~ ^release/ || "$HEAD" =~ ^hotfix/ || "$HEAD" == "main" ]]; then
    echo "OK: Policy satisfied -- $HEAD -> develop is allowed."
  else
    echo "::error::[FAILED] Blocked: PRs to 'develop' must come from main, feature/*, release/*, or hotfix/*."
    echo "::error::   Got: '$HEAD' -> 'develop'"
    exit 1
  fi
fi
if [[ "$BASE" =~ ^release/ ]]; then
  if [[ "$HEAD" =~ ^bugfix/ ]]; then
    echo "OK: Allowed -- $HEAD -> $BASE."
  else
    echo "::error::[FAILED] Blocked: PRs to 'release/*' must come from bugfix/*."
    echo "::error::   Got: '$HEAD' -> '$BASE'"
    exit 1
  fi
fi
