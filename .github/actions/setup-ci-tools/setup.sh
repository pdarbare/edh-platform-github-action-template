#!/usr/bin/env bash
set -euo pipefail

need_cmd() {
  command -v "$1" >/dev/null 2>&1
}

if ! need_cmd terraform; then
  echo "Installing Terraform"
  TF_VERSION="${TERRAFORM_VERSION:-1.9.8}"
  ARCH="$(uname -m)"
  case "$ARCH" in
    x86_64) TF_ARCH=amd64 ;;
    aarch64|arm64) TF_ARCH=arm64 ;;
    *) echo "Unsupported architecture: $ARCH"; exit 1 ;;
  esac
  TMP_DIR="$(mktemp -d)"
  curl -fsSL "https://releases.hashicorp.com/terraform/${TF_VERSION}/terraform_${TF_VERSION}_linux_${TF_ARCH}.zip" -o "${TMP_DIR}/terraform.zip"
  unzip -o "${TMP_DIR}/terraform.zip" -d "${TMP_DIR}"
  sudo install -m 0755 "${TMP_DIR}/terraform" /usr/local/bin/terraform
  rm -rf "${TMP_DIR}"
fi
terraform version

if ! need_cmd databricks; then
  echo "Installing Databricks CLI"
  curl -fsSL https://raw.githubusercontent.com/databricks/setup-cli/main/install.sh | sudo sh
fi
databricks --version

if ! python3 -c 'import yaml, jsonschema, sqlfluff, sqlglot' >/dev/null 2>&1; then
  echo "Installing Python quality packages"
  PIP_ARGS=(--quiet)
  if python3 -m pip install --help 2>/dev/null | grep -q -- '--break-system-packages'; then
    PIP_ARGS+=(--break-system-packages)
  fi
  python3 -m pip install "${PIP_ARGS[@]}" --upgrade pip
  python3 -m pip install "${PIP_ARGS[@]}" 'pyyaml>=6.0.2' 'jsonschema>=4.25.0' 'sqlfluff==4.2.0' sqlglot
fi

echo "CI tools are ready"
