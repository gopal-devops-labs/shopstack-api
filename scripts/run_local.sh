#!/usr/bin/env bash
# Run the API tier on this machine, without containers:
#   database (SQLite file, or PostgreSQL if DATABASE_URL points at one) -> API on :8000
# Ctrl-C stops it. To run the whole store (web + API), see the shopstack system repo.
set -euo pipefail

cd "$(dirname "$0")/.."
VENV_BIN="${VENV_BIN:-.venv/bin}"
API_PORT="${API_PORT:-8000}"
API_HOST="${API_HOST:-127.0.0.1}"

if [[ ! -x "$VENV_BIN/uvicorn" ]]; then
  echo "Virtual environment not found. Run: make setup" >&2
  exit 1
fi

if [[ -f .env ]]; then
  # Load KEY=value lines from .env, but variables already set in the shell win,
  # e.g.  DATABASE_URL=postgresql://... make run
  while IFS='=' read -r key value || [[ -n "$key" ]]; do
    [[ -z "$key" || "$key" == \#* ]] && continue
    if [[ -z "${!key+x}" ]]; then export "$key=$value"; fi
  done < .env
else
  echo "No .env file; using defaults (copy .env.example to .env to change them)."
fi

echo "==> Migrating and seeding the database"
"$VENV_BIN/python" -m shopstack_api migrate
"$VENV_BIN/python" -m shopstack_api seed

echo "==> Starting API on http://localhost:$API_PORT (docs: /docs)  Ctrl-C to stop"
exec "$VENV_BIN/uvicorn" --factory shopstack_api.main:create_app \
  --host "$API_HOST" --port "$API_PORT" --no-access-log
