set -euo pipefail
echo "=== Build Artifacts ==="
echo "Bundle name: $BUNDLE_NAME"
mkdir -p tmp
zip -qr "tmp/$BUNDLE_NAME" . \
  -x ".git/*" ".databricks/*" "tmp_exec/*" \
  -x "cicd/*" \
  -x "application.properties" \
  -x "setup.py" \
  -x "tests/*" \
  -x ".sqlfluff" ".sqlfluffignore" \
  -x ".scanner/*" ".scannerwork/*" ".sonar/*" \
  -x "sonar-issues.json" \
  -x "tmp/*" \
  -x "**/__pycache__/*" "**/*.pyc"
echo "Bundle created: tmp/$BUNDLE_NAME ($(du -sh tmp/$BUNDLE_NAME | cut -f1))"
