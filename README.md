# shopstack-api

[![ci](https://github.com/gopal-devops-labs/shopstack-api/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gopal-devops-labs/shopstack-api/actions/workflows/ci.yml?query=branch%3Amain) [![release](https://github.com/gopal-devops-labs/shopstack-api/actions/workflows/release.yml/badge.svg)](https://github.com/gopal-devops-labs/shopstack-api/actions/workflows/release.yml)

The API tier of ShopStack, a small three-tier store (web → API → PostgreSQL) used as the workload for DevOps, DevSecOps and platform-engineering labs. The API owns the catalog, orders and the database schema.

This repo shows one service team shipping a service the enterprise way: a hardened image built once and signed, an SBOM, a Helm chart that passes Pod Security `restricted`, a published and tested API contract, and a pipeline built from shared, version-pinned workflows.

> **About this project:** a personal lab project by Gopal Sudarsanam, built with AI pair-programming (Claude Code). I made the architecture and platform decisions, and I review, test and run every change myself.

## What this repo delivers

| Artifact | Where | Controls |
| --- | --- | --- |
| Container image | `ghcr.io/gopal-devops-labs/shopstack-api:X.Y.Z` | Non-root (uid 10001), no pip or build tools, OS patches at build time, Trivy gate, SBOM attestation, keyless cosign signature. No `latest` tag. |
| Helm chart | `oci://ghcr.io/gopal-devops-labs/charts/shopstack-api` | Pod Security `restricted`, read-only root filesystem, secrets as files, NetworkPolicy, PodDisruptionBudget, HPA, migration as a hook Job, `helm test`. Signed; a version is never overwritten. |
| API contract | [`contract/openapi.json`](contract/openapi.json) | Generated from the code, tested against real responses, breaking-change check on every pull request. |
| Local stack | [`compose.yaml`](compose.yaml) | PostgreSQL, migrate, seed and API in start order; same hardening as Kubernetes; secrets as files. |

## Run it locally

Needs Docker with Compose v2 (Colima or Docker Desktop), `make` and `python3`.

```bash
git clone https://github.com/gopal-devops-labs/shopstack-api.git && cd shopstack-api
make compose-test     # build the image, start PostgreSQL → migrate → seed → API, run the smoke test
```

- API: <http://localhost:8000/api/v1/products>, interactive docs: <http://localhost:8000/docs>
- Probes and telemetry: `/healthz`, `/readyz`, `/version`, `/metrics`
- `make compose-logs S=api`, `make compose-down` (keeps data), `make compose-reset` (deletes data and local secrets)
- Use the published image instead of building: `API_IMAGE=ghcr.io/gopal-devops-labs/shopstack-api:1.1.2 make compose-up`

Clients in other Compose projects reach the API as `http://shopstack-api:8000` on the shared Docker network `shopstack`, which `make compose-up` creates. The database stays on a network only the API joins.

Without containers (Python 3.12+): `make setup`, `make test` (62 tests on SQLite; one more runs only on PostgreSQL), `make run`.

## Delivery pipeline

Built from the shared reusable workflows in `gopal-devops-labs/shopstack-ci`, pinned to `@v1`. Third-party actions are pinned by commit SHA, and every job gets the least-privilege token it needs (`contents: read` by default; `packages: write` and `id-token: write` only where it publishes and signs).

| When | What runs |
| --- | --- |
| Every pull request | ruff, pip-audit, pytest on SQLite and PostgreSQL 17, contract up to date, oasdiff breaking-change check, gitleaks (full history), actionlint, ShellCheck, hadolint, **one** image build, Trivy gate (fixable HIGH/CRITICAL; fixable findings of every severity also go to GitHub code scanning), smoke test of the built image. Chart: lint, render, kubeconform, Trivy misconfiguration gate, and a failure if the chart changed without a version bump. |
| Push to `main` | Push `sha-<7>`, attach a signed SPDX SBOM, sign with cosign (keyless, GitHub OIDC). Publish and sign a new chart version. |
| Tag `vX.Y.Z` | Refuse a tag that doesn't match the code; publish `X.Y.Z` and `X.Y`, sign, attest, and create the GitHub Release with the SBOM. |

**Verify before you deploy.** The signing identity is the shared workflow, not this repo, so only the platform's image job can produce a trusted signature:

```bash
IMAGE=ghcr.io/gopal-devops-labs/shopstack-api
DIGEST=$(docker buildx imagetools inspect $IMAGE:1.1.2 --format '{{json .Manifest.Digest}}' | tr -d '"')
cosign verify $IMAGE@$DIGEST \
  --certificate-identity-regexp '^https://github.com/gopal-devops-labs/shopstack-ci/\.github/workflows/container-image\.yml@' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Releasing: raise the version in `pyproject.toml` and `shopstack_api/__init__.py`, update [CHANGELOG.md](CHANGELOG.md), merge, then push the tag `vX.Y.Z`.

## Deploy on Kubernetes

```bash
helm upgrade --install shopstack-api oci://ghcr.io/gopal-devops-labs/charts/shopstack-api --version 0.2.3 \
  --namespace shopstack --values my-environment.yaml --wait --rollback-on-failure
```

The platform provides the namespace (Pod Security `restricted`), a Secret with `database_url` and `admin_api_key`, and PostgreSQL (in the cloud: Azure Database for PostgreSQL ↔ Amazon RDS, allowed by address range). Every value, and how to verify the chart's signature: [chart/README.md](chart/README.md).

## Operating it

| Concern | How |
| --- | --- |
| Health | `/healthz` (liveness, never touches the database), `/readyz` (database reachable and schema migrated, with its own time limit) |
| Releases | Migrations are a separate release step (`python -m shopstack_api migrate`), run once before rollout, never on startup; they must be backward compatible with the previous release |
| Secrets | Read from files (`DATABASE_URL_FILE`, `ADMIN_API_KEY_FILE`), so Kubernetes Secrets, the Key Vault ↔ Secrets Manager CSI drivers and Vault Agent all work without a cloud SDK in the app |
| Telemetry | JSON logs with request IDs, Prometheus metrics with route templates, OpenTelemetry traces over OTLP |
| Drills | `CHAOS_LATENCY_MS` and `CHAOS_ERROR_RATE` inject latency and 503s into business endpoints only |
| Shutdown | SIGTERM drains in-flight requests |

Every setting, endpoint, metric, the data model, tests and troubleshooting: [docs/reference.md](docs/reference.md).

## Design decisions

- [ADR 0001](docs/adr/0001-openapi-contract-tested-on-both-sides.md): the OpenAPI document is the contract with clients, tested on both sides.
- [ADR 0002](docs/adr/0002-api-owns-the-database-schema.md): this service owns the database schema; the platform owns the database server.

## License

Shared as is under the [MIT license](LICENSE): fork it and use it freely. It isn't maintained for outside contributions, so issues and pull requests are turned off.
