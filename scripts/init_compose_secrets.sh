#!/usr/bin/env bash
# Create the local secrets the Compose stack needs, once:
#   .local/secrets/db_password     PostgreSQL password (random)
#   .local/secrets/database_url    connection URL for the API, using that password
#   .local/secrets/admin_api_key   API admin key (random)
#
# Existing files are kept, so the password always matches the database volume.
# To start over: make compose-reset (deletes the database volume and these files).
#
# Lab only. The folder is git-ignored and readable only by you (mode 700). The
# files themselves are mode 644 because Compose (outside Swarm) bind-mounts
# them unchanged, and the containers run as non-root users that must read them.
# Real environments use a secret store instead: Kubernetes Secrets (Sealed
# Secrets / External Secrets), Vault, Azure Key Vault or AWS Secrets Manager.
set -euo pipefail

dir="$(cd "$(dirname "$0")/.." && pwd)/.local/secrets"
mkdir -p "$dir"
chmod 700 "$dir"

random() { LC_ALL=C tr -dc 'a-zA-Z0-9' </dev/urandom | head -c "$1"; }

write_once() {
  local name="$1" value="$2"
  if [[ -s "$dir/$name" ]]; then
    echo "kept     .local/secrets/$name"
  else
    (umask 022; printf '%s' "$value" >"$dir/$name")
    echo "created  .local/secrets/$name"
  fi
}

write_once db_password "$(random 32)"
password="$(cat "$dir/db_password")"
write_once database_url "postgresql://shopstack:${password}@postgres:5432/shopstack"
write_once admin_api_key "$(random 40)"
