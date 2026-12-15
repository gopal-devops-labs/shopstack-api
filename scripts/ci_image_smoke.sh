#!/usr/bin/env bash
# Smoke test a freshly built API image before it is pushed (milestone 3, spec CI-09):
# migrate and seed a SQLite volume, start the API, then run scripts/smoke_test.py --write.
#
#   scripts/ci_image_smoke.sh shopstack-api:ci
#
# Runs in CI (container-image.yml) and locally after `make image` (image shopstack-api:dev).
set -euo pipefail

image="${1:?usage: $0 <image reference>}"
name="shopstack-api-smoke-$$"
volume="shopstack-api-smoke-$$"
port="${SMOKE_PORT:-18000}"

cleanup() {
  status=$?
  if [[ $status -ne 0 ]] && docker container inspect "$name" >/dev/null 2>&1; then
    echo "==> API logs (last 30 lines)"
    docker logs --tail 30 "$name" || true
  fi
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$volume" >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT

docker volume create "$volume" >/dev/null
echo "==> Migrate and seed (SQLite in a throwaway volume)"
docker run --rm -v "$volume:/app/data" "$image" python -m shopstack_api migrate
docker run --rm -v "$volume:/app/data" "$image" python -m shopstack_api seed

echo "==> Start the API on 127.0.0.1:$port"
docker run -d --name "$name" -p "127.0.0.1:$port:8000" -v "$volume:/app/data" "$image" >/dev/null
for _ in $(seq 1 30); do
  curl -fs "http://127.0.0.1:$port/readyz" >/dev/null 2>&1 && break
  sleep 1
done

python3 scripts/smoke_test.py --url "http://127.0.0.1:$port" --write
