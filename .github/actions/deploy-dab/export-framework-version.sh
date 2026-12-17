# Optional override only: this step must never fail a job, so a malformed requirements.json is ignored here
# (the existing 'Download requirements' step is the one that validates the file).
if [ -f requirements.json ]; then
  VER=$(jq -r '[.[] | select(.packageName == "edh_dbx_framework") | .version][0] // empty' requirements.json 2>/dev/null || true)
  if [ -n "$VER" ]; then
    echo "BUNDLE_VAR_framework_version=$VER" >> "$GITHUB_ENV"
    echo "Bundle variable framework_version=$VER (from requirements.json)"
  else
    echo "No edh_dbx_framework entry in requirements.json - framework_version is left to databricks.yml."
  fi
else
  echo "requirements.json not found - framework_version is left to databricks.yml."
fi
