# Changelog

All notable changes to shopstack-api. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Chart 0.3.0: an optional ServiceMonitor (`metrics.serviceMonitor.enabled`, `interval`, `labels`), so a Prometheus Operator scrapes `/metrics` on every API pod. Off by default; the default output is unchanged.

### Fixed
- Chart 0.2.3: a chart release that doesn't change the pods no longer restarts them. Two things changed with every chart version and rolled the Deployment: the `helm.sh/chart` label on the pod template, and the `checksum/config` annotation, which hashed the whole ConfigMap including that label. Pods now get the standard labels without it, and the checksum covers only the ConfigMap's data. Upgrading to 0.2.3 restarts the pods once.

### Changed
- Chart 0.2.2: deploys API 1.1.2 by default (`appVersion`).

## [1.1.2] - 2026-12-18

### Fixed
- `/readyz` no longer takes every pod out of the Service while a migration holds a lock on `alembic_version`. The check waits at most 500 ms for the lock (`lock_timeout`, PostgreSQL); when the lock is the only problem, a process that has already read a migrated schema stays ready and answers `"schema_locked": true` with the last revision it saw. A new process that has never read the schema stays not ready (`reason: schema_locked`). Found in a failing-migration drill: an `ACCESS EXCLUSIVE` lock made every readiness check wait for the 5 s statement timeout, every API pod went unready, and the web tier showed its 503 page. The contract changed only in the endpoint's description and version number.

### Added
- `compose.yaml`: this service's own local stack (PostgreSQL → migrate → seed → API) with the container hardening used on Kubernetes and secrets as files. `make compose-up`, `compose-test`, `compose-down`, `compose-reset`. Clients in other Compose projects reach it as `shopstack-api:8000` on the shared `shopstack` network.
- `docs/reference.md` (the detailed reference, moved out of the README) and `docs/adr/` (decisions on the API contract and schema ownership).

### Changed
- README rewritten around what this repo delivers: image, chart, contract, pipeline, operations.
- Chart 0.2.1: comments only, no change to rendered objects.

## [1.1.1] - 2026-12-16

No change to the API or its contract (only the version number in `contract/openapi.json`). First version whose image CI builds, signs and publishes with SemVer tags (`1.1.1`, `1.1`).

### Added
- `chart/`: Helm chart for Kubernetes. Runs under Pod Security `restricted`; secrets mounted as files from an existing Secret; migration as a `pre-install,pre-upgrade` hook Job and optional seed as a `post-install,post-upgrade` hook Job; HPA, PodDisruptionBudget, NetworkPolicy (ingress from the web tier, egress to PostgreSQL only); `helm test` against `/readyz`; strict `values.schema.json`.
- CI `chart` job (shopstack-ci `helm-chart.yml`): lint, render, kubeconform, Trivy misconfiguration gate; a changed chart must raise its version; `main` publishes and signs new chart versions to `oci://ghcr.io/gopal-devops-labs/charts/shopstack-api`.

## [1.1.0] - 2026-12-15

### Changed
- **Behavior change:** `PATCH /api/v1/products/{id}` with nothing to update (an empty body `{}`, or only `null` values) now returns 422 `validation_failed` with the message `Nothing to update: send at least one of name, description, price, stock`. Before, it returned 200 and changed nothing, which hid client bugs. The 422 response was already in the contract, so `contract/openapi.json` changed only its version number.
- `Dockerfile`: the build metadata (`APP_VERSION`, `GIT_SHA`, `BUILD_TIME` and the OCI labels) is declared after the slow layers, so a rebuild with new metadata reuses the `apt-get upgrade` and virtual-environment layers (about 1 s instead of about 35 s). Image license label set to `MIT`.

### Added
- Tests for 8 documented behaviors that had none: the 100-product and 50-order list limits, the 100-character search limit, rejecting `sku` in a `PATCH`, the order name and price snapshot, the generic 500 with details logged only, the request log line, and the PostgreSQL statement timeout. 63 tests in total.
- `Dockerfile` and `.dockerignore`: two-stage image on `python:3.13-slim-trixie`, non-root (uid 10001), Debian security updates applied, pip removed from the runtime image, OCI labels, build metadata (`APP_VERSION`, `GIT_SHA`, `BUILD_TIME`) shown by `/version`. Trivy found no fixable HIGH/CRITICAL vulnerabilities when this was added.
- `make image`, `make image-scan` (Trivy) and `make image-run`. `make image-run` migrates and seeds a SQLite volume, then serves on :8000.
- `LICENSE`: MIT. Author, license (`license = "MIT"`) and license file declared in `pyproject.toml`.

## [1.0.0] - 2026-11-16

First release as its own repository. Before this, the API lived in `services/api` of the `shopstack` repo (version 0.1.0).

### Added
- `contract/openapi.json`: the published API contract, generated from the code and committed. `make contract` regenerates it; a test fails when it is out of date.
- `python -m shopstack_api openapi [--output FILE]` prints the contract.
- Provider-side contract tests: real responses, including errors, are validated against the contract.
- Service-only `scripts/run_local.sh` and `scripts/smoke_test.py`.

### Fixed
- The contract now documents the error bodies the API really sends: `ValidationErrorOut` for 422 (was FastAPI's default `{"detail": [...]}`, which the API never returned), `InsufficientStockOut` for 409 on `POST /orders`, and 503 on every `/api/v1` route (fault injection). Response bodies themselves did not change.
