#!/usr/bin/env bash
# Re-pin the full dependency tree into requirements.txt.
# Installs the direct dependencies from pyproject.toml into a throwaway virtual
# environment and freezes the result, so the lock file holds exactly what was tested.
# Run with the same Python version the service ships with (PYTHON=python3.13).
set -euo pipefail

cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python3.13}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp" build ./*.egg-info' EXIT

"$PYTHON" -m venv "$tmp/venv"
"$tmp/venv/bin/pip" install --quiet --upgrade pip
"$tmp/venv/bin/pip" install --quiet .
{
  echo "# Pinned by scripts/lock_requirements.sh on $(date -u +%Y-%m-%d) with $("$PYTHON" --version)."
  echo "# Edit the direct dependencies in pyproject.toml, then run: make lock"
  "$tmp/venv/bin/pip" freeze --exclude-editable | grep -v -i "^shopstack-"
} > requirements.txt
echo "locked requirements.txt ($(grep -vc '^#' requirements.txt) packages)"
