# shopstack-api

The **API tier (middleware)** of ShopStack, a small three-tier sample store used as the workload for a series of DevOps / DevSecOps / platform-engineering labs. It owns the catalog, stock, orders and the database schema, and it is the only tier that talks to the database.

<ins>**About this project:**</ins> a personal lab project by Gopal Sudarsanam. I set the requirements and made the architecture decisions (see the ADRs in the [`shopstack`](https://github.com/gopal-devops-labs/shopstack) repo), and **built it with AI pair-programming (Claude Code)**. I review, test and run every change myself, and use it as the workload for my DevOps and platform-engineering labs.

| Part of ShopStack | Repository |
| --- | --- |
| System docs, end-to-end smoke test, run-everything script | [`shopstack`](https://github.com/gopal-devops-labs/shopstack) |
| **API tier** (this repo) | `shopstack-api` |
| Web tier (user interface) | [`shopstack-web`](https://github.com/gopal-devops-labs/shopstack-web) |

This repo is one independently built, versioned and deployed unit. Its only connection to the web tier is the HTTP contract in [`contract/openapi.json`](contract/openapi.json). What the service must do, requirement by requirement, is in [`specs/spec.md`](specs/spec.md).

> **Scope:** application code, tests and local developer tooling. The Dockerfile arrives here in Project 1 (app teams usually own their Dockerfile). Kubernetes, Helm, Terraform, Ansible and pipelines live in the platform repos.

## Contents

- [Quick start](#quick-start)
- [Using the API](#using-the-api)
- [The API contract](#the-api-contract)
- [Repository layout](#repository-layout)
- [Configuration](#configuration)
- [Operational features](#operational-features)
- [Data model and migrations](#data-model-and-migrations)
- [Testing](#testing)
- [Running against PostgreSQL](#running-against-postgresql)
- [Container image](#container-image)
- [Helm chart](#helm-chart)
- [Contract for platform projects](#contract-for-platform-projects)
- [Versioning and releases](#versioning-and-releases)
- [Troubleshooting](#troubleshooting)
- [Design decisions and limits](#design-decisions-and-limits)

## Quick start

Prerequisites: macOS or Linux, Python 3.12 or newer (3.13 recommended; the pins were tested with it) and `make`.

```bash
git clone https://github.com/gopal-devops-labs/shopstack-api.git
cd shopstack-api
make setup      # .venv, pinned dependencies, test tools, .env from .env.example
make test       # 63 tests (62 on SQLite; 1 is PostgreSQL only), about 10 seconds
make run        # migrate + seed SQLite, then serve on :8000
```

Open <http://localhost:8000/docs> for the interactive documentation. In a second terminal: `make smoke` (read-only) or `make smoke-write` (also places an order).

To run the whole store (web + API), use the [`shopstack`](https://github.com/gopal-devops-labs/shopstack) system repo: `make bootstrap && make run`.

## Using the API

| Method and path | Auth | Purpose | Main responses |
| --- | --- | --- | --- |
| `GET /api/v1/products?q=` | | List products, optional search by name or SKU | 200, 422 |
| `GET /api/v1/products/{id}` | | One product | 200, 404 |
| `POST /api/v1/products` | admin | Create a product | 201, 401, 409 (SKU exists), 422, 503 (admin disabled) |
| `PATCH /api/v1/products/{id}` | admin | Change name, description, price or stock | 200, 401, 404, 422 |
| `POST /api/v1/orders` | | Place an order (1-20 lines, quantity 1-10 each) | 201, 404 (unknown product), 409 (insufficient stock), 422 |
| `GET /api/v1/orders?email=` | | Orders for an email, newest first | 200, 422 |
| `GET /api/v1/orders/{id}` | | One order | 200, 404 |

Every `/api/v1` route can also return 503 when fault injection is on. Admin writes need the `X-API-Key` header matching `ADMIN_API_KEY` (`local-dev-admin-key` in `.env.example`). The examples read the key from your shell, so no key is typed into a command:

```bash
export ADMIN_API_KEY=local-dev-admin-key   # the .env.example value; never a real key in shell history

curl -s -X POST localhost:8000/api/v1/products \
  -H "X-API-Key: $ADMIN_API_KEY" -H 'Content-Type: application/json' \
  -d '{"sku":"TB-9001","name":"Travel Backpack","description":"Carry-on size.","price":59.50,"stock":7}'

curl -s -X PATCH localhost:8000/api/v1/products/7 \
  -H "X-API-Key: $ADMIN_API_KEY" -H 'Content-Type: application/json' -d '{"stock":20}'

curl -s -X POST localhost:8000/api/v1/orders -H 'Content-Type: application/json' \
  -d '{"customer_email":"pat@example.com","items":[{"product_id":1,"quantity":2}]}'
```

Errors always have the same shape. Clients branch on `error`, never on `message`:

```json
{"error": "insufficient_stock", "message": "Only 3 left in stock for product 6 (requested 5)", "product_id": 6, "available": 3}
{"error": "validation_failed", "message": "customer_email: ...", "details": ["customer_email: ..."]}
```

## The API contract

[`contract/openapi.json`](contract/openapi.json) is the OpenAPI 3.1 document generated from the code. It is the **only** thing the web tier depends on.

- **It is committed.** Every contract change appears in the pull request as a diff of that file, so reviewers see when a field is removed or renamed. `make contract` regenerates it, and a test fails if it is out of date.
- **The API proves it keeps its own contract** (provider side). `tests/test_api_contract.py` sends real requests to the real API and validates every response against the document, error responses included.
- **Consumers pin a released copy.** `shopstack-web` keeps a copy of this file from a release tag and tests its fake API and its own requests against it (consumer side).
- **Breaking changes** (removing or renaming a field, changing a type, adding a required request field) need a new major version and a new path (`/api/v2`), or an expand-and-contract sequence: add the new field, release, move consumers over, then remove the old field in a later major release. Adding optional fields or new endpoints is a minor release.

Found while splitting the repos: FastAPI's generated document said 422 errors look like `{"detail": [...]}`, but this API really sends `{"error", "message", "details"}`, and the 409 extra fields weren't documented. A consumer coding against the published document would have parsed errors wrongly. The routes now declare their real error models, and the provider-side test keeps them honest.

## Repository layout

```text
shopstack-api/
├── Makefile                  # make help
├── Dockerfile                # container image (two stages, non-root)
├── .dockerignore             # allow-list of files sent to the image build
├── pyproject.toml            # package, direct dependencies, ruff and pytest settings
├── requirements.txt          # full pinned dependency tree (what was tested)
├── requirements-dev.txt      # pytest, ruff, jsonschema
├── .env.example              # local settings template (copy to .env; never commit .env)
├── contract/openapi.json     # the published API contract (generated; committed)
├── chart/                    # Helm chart (milestone 4): see chart/README.md
├── specs/spec.md             # requirements with IDs, each traced to its tests
├── scripts/
│   ├── run_local.sh          # migrate, seed, serve on :8000
│   ├── smoke_test.py         # post-deploy smoke test for this service (standard library only)
│   └── lock_requirements.sh  # re-pin requirements.txt
├── shopstack_api/
│   ├── main.py               # FastAPI app: middleware, routes, probes
│   ├── config.py             # settings from environment variables / *_FILE
│   ├── contract.py           # builds the OpenAPI document
│   ├── db.py                 # engine for SQLite or PostgreSQL, readiness ping
│   ├── models.py             # tables (SQLAlchemy)
│   ├── schemas.py            # request/response bodies
│   ├── services.py           # business logic (no HTTP here)
│   ├── observability.py      # JSON logs, Prometheus metrics, OpenTelemetry
│   ├── migrate.py, migrations/  # Alembic
│   ├── seed.py               # sample catalog (idempotent)
│   └── __main__.py           # CLI: migrate, seed, check-config, openapi
└── tests/
    ├── openapi_contract.py   # small OpenAPI request/response checker (same file in shopstack-web)
    └── test_*.py
```

## Configuration

All settings are environment variables. Any setting can also be read from a file: set `NAME_FILE=/path` instead of `NAME` (the file wins). Kubernetes Secret volumes, the Secrets Store CSI driver (Key Vault ↔ Secrets Manager), Docker secrets, Vault Agent and Ansible-templated files all hand secrets over this way, so **the app contains no cloud SDK and no secret-manager client**.

Invalid values stop the service at startup with a clear message. `python -m shopstack_api check-config` validates settings without starting.

| Variable | Default | Secret | Description |
| --- | --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./data/shopstack.db` | **yes** | `sqlite:///path` or `postgresql://user:pass@host:5432/db` (`postgres://` also accepted). |
| `ADMIN_API_KEY` | not set | **yes** | Enables admin endpoints. Not set means admin endpoints return 503. |
| `APP_ENV` | `local` | | Environment name in `/version`, logs and traces. |
| `APP_VERSION` | package version | | Set by the build pipeline. |
| `GIT_SHA` / `BUILD_TIME` | `unknown` | | Set by the build pipeline. Shown in `/version` and `shopstack_build_info`. |
| `LOG_LEVEL` | `INFO` | | `DEBUG`, `INFO`, `WARNING`, `ERROR`. |
| `LOG_FORMAT` | `json` | | `json` for platforms, `text` for a terminal. |
| `DOCS_ENABLED` | `true` | | Serve `/docs` and `/openapi.json`. Consider `false` in production. |
| `DB_POOL_SIZE` | `5` | | PostgreSQL connections per process (plus the same number of overflow connections). |
| `DB_STATEMENT_TIMEOUT_MS` | `5000` | | PostgreSQL cancels queries running longer than this (`0` = no limit). |
| `READINESS_TIMEOUT_SECONDS` | `2` | | Time limit for the database check in `/readyz`. |
| `CHAOS_LATENCY_MS` | `0` | | Adds this delay to every `/api/...` request. |
| `CHAOS_ERROR_RATE` | `0` | | Fraction (0-1) of `/api/...` requests that fail with 503. |
| `OTEL_ENABLED` | `false` | | Turn on OpenTelemetry tracing. |
| `OTEL_SERVICE_NAME` | `shopstack-api` | | Service name in traces. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | SDK default | | Standard OpenTelemetry variable, for example `http://otel-collector:4318`. |

## Operational features

| Endpoint | Purpose | Notes |
| --- | --- | --- |
| `GET /healthz` | **Liveness** | Never touches the database, so a database outage doesn't restart healthy processes. |
| `GET /readyz` | **Readiness** | Database reachable **and** schema migrated (returns the revision). Own time limit, one check at a time: a hanging database gives a fast 503 (`database_timeout`), not piled-up threads. |
| `GET /version` | What is running | Service, version, git SHA, build time, environment, host. |
| `GET /metrics` | Prometheus metrics | Don't expose through the public ingress. |

- **Response headers:** `X-Request-ID`, `X-Served-By`, `X-App-Version`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cache-Control: no-store`.
- **Logs:** one JSON object per line on stdout with `service`, `level`, `request_id` and, with tracing, `trace_id` / `span_id`. Probe and scrape requests are not logged.
- **Request IDs:** an incoming `X-Request-ID` is kept (if it is safe) or created, so the web tier's ID shows up in this tier's logs.
- **Metrics:** `http_requests_total{method,route,status}`, `http_request_duration_seconds`, `http_requests_in_flight`, `shopstack_orders_placed_total`, `shopstack_order_value_cents_total`, `shopstack_order_failures_total{reason}`, `shopstack_build_info`, `process_*`, `python_*`. Routes are templates (`/api/v1/products/{product_id}`) to keep cardinality low.
- **Traces:** with `OTEL_ENABLED=true`, HTTP and SQL spans go over OTLP/HTTP; the incoming W3C `traceparent` from the web tier joins them to the same trace.
- **Fault injection:** `CHAOS_LATENCY_MS` and `CHAOS_ERROR_RATE` affect `/api/...` only, never probes or metrics. The API logs a warning at startup when they are on.
- **Graceful shutdown:** on SIGTERM uvicorn drains in-flight requests and the app closes its pool.

## Data model and migrations

```mermaid
erDiagram
    products ||--o{ order_items : "ordered as"
    orders ||--|{ order_items : contains
    products {
        int id PK
        string sku UK
        string name
        int price_cents
        int stock "CHECK >= 0"
    }
    orders {
        int id PK
        string customer_email "indexed"
        string status
        int total_cents
    }
    order_items {
        int id PK
        int order_id FK
        int product_id FK
        string product_name "snapshot"
        int unit_price_cents "snapshot"
        int quantity "CHECK > 0"
    }
    outbox_events {
        int id PK
        string event_type
        string aggregate_id
        text payload "JSON"
        datetime published_at "null = not yet published"
    }
```

- **This repo owns the schema.** No other service reads or writes these tables; they get data through the API (or, later, the Kafka events).
- Money is stored in whole cents. Order lines snapshot name and price.
- **Stock can't be oversold:** one conditional `UPDATE ... WHERE stock >= n`, rows locked in id order, full rollback if any line fails. A test races 10 buyers for 3 units.
- **Transactional outbox:** the `order.placed` event is written in the same transaction as the order. A relay (later project) publishes it to Kafka, so a Kafka outage can't fail or lose orders.

Migrations are a **release step**, never a side effect of starting the API:

```bash
python -m shopstack_api migrate          # apply (idempotent)
python -m shopstack_api migrate --sql    # print the SQL for review
python -m shopstack_api seed             # sample catalog (idempotent)
```

Run `migrate` once per release before rollout: a pipeline stage, a Kubernetes Job or Helm pre-upgrade hook, an Argo CD PreSync hook, or an Ansible `run_once` task. Readiness accepts any migrated revision, so migrations must be backward compatible with the previous release (expand first, contract later). A test fails if `models.py` changes without a matching migration.

## Testing

```bash
make test             # 62 tests on SQLite (the statement-timeout test needs PostgreSQL)
make contract-check   # only: is contract/openapi.json up to date?
make lint             # ruff: style, likely bugs, security rules (bandit set), import order
```

Covered: catalog and admin auth, validation, orders and totals, all-or-nothing stock reservation, concurrency, the outbox row, metrics, request IDs, security headers, docs switch, chaos switches, liveness vs readiness (unmigrated, unreachable and hanging database), tracing spans (HTTP and SQL), settings and secret files, URL masking, migrations vs models, downgrade/upgrade, the CLI, and **the contract** (committed file up to date; real responses, including errors, match it; the checker catches drift).

## Running against PostgreSQL

PostgreSQL is what the platform projects use (Azure Database for PostgreSQL Flexible Server ↔ Amazon RDS for PostgreSQL). With a throwaway local container (Colima or Docker Desktop):

```bash
docker run -d --rm --name shopstack-pg -p 127.0.0.1:5432:5432 \
  -e POSTGRES_USER=shopstack -e POSTGRES_PASSWORD=localdev -e POSTGRES_DB=shopstack postgres:17-alpine
docker exec shopstack-pg createdb -U shopstack shopstack_test

DATABASE_URL=postgresql://shopstack:localdev@127.0.0.1:5432/shopstack make run
make test-postgres TEST_DATABASE_URL=postgresql://shopstack:localdev@127.0.0.1:5432/shopstack_test   # drops/recreates tables

docker stop shopstack-pg
```

The password is a local throwaway value. Real credentials come from the platform's secret store.

## Container image

The image is this service's release artifact: built once, then deployed unchanged to every environment (Compose, Kubernetes, VMs, cloud). Only configuration differs.

```bash
make image            # docker build -t shopstack-api:dev (with version, git SHA, build time)
make image-scan       # Trivy: fails on HIGH/CRITICAL vulnerabilities that have a fix
make image-run        # migrate + seed a SQLite volume, then serve on http://localhost:8000
```

One image, three commands:

| Command | Purpose |
| --- | --- |
| *(default)* | Serve the API on port 8000 |
| `python -m shopstack_api migrate` | Apply migrations. Run once per release, before the new version starts (a Compose service, Kubernetes Job or Helm hook). |
| `python -m shopstack_api seed` | Load the sample catalog (idempotent) |

- **Two stages.** The build stage installs the pinned `requirements.txt` and the service into `/opt/venv`; the runtime stage copies only that folder onto a clean `python:3.13-slim-trixie`. No compilers, pip caches, tests or source tree ship.
- **Non-root:** user `app`, uid/gid `10001`, so Kubernetes can enforce `runAsNonRoot`.
- **Smaller attack surface:** Debian security updates are applied at build time, and pip is removed from the runtime image (nothing is installed at runtime).
- **Build metadata:** `APP_VERSION`, `GIT_SHA` and `BUILD_TIME` build arguments become environment variables (shown by `/version`) and OCI labels.
- **Graceful shutdown:** Uvicorn runs as PID 1 (exec form) and drains requests for up to 20 seconds after SIGTERM.
- **`.dockerignore` is an allow-list,** so `.env`, `.git`, `.venv` and local databases can never end up in the image.
- **SQLite** is written to `/app/data` (mount a volume). With PostgreSQL (`DATABASE_URL` or `DATABASE_URL_FILE`), the container needs no writable disk.

## Helm chart

[`chart/`](chart/README.md) deploys the API on Kubernetes: Pod Security `restricted`, secrets mounted as files from an existing Secret, the migration as a `pre-install,pre-upgrade` hook Job, HPA, PodDisruptionBudget, NetworkPolicy (web tier in; database out, by pod label or, for a managed database, by address) and a `helm test` pod. CI lints, renders, validates and scans it on every pull request, requires a version bump when it changes, and publishes and signs new versions from `main`:

```bash
helm upgrade --install shopstack-api oci://ghcr.io/gopal-devops-labs/charts/shopstack-api --version 0.2.0 \
  --namespace shopstack --values my-environment.yaml --wait --rollback-on-failure
```

What the platform must provide (namespace, Secret, PostgreSQL), every value, and how to verify the signature: [chart/README.md](chart/README.md). The kind lab that runs it, with the results of nine failure drills: [shopstack `kind/`](https://github.com/gopal-devops-labs/shopstack/tree/main/kind).

## Contract for platform projects

| Topic | Value |
| --- | --- |
| Image | `Dockerfile` in this repo; runs as uid 10001, port 8000 ([Container image](#container-image)) |
| Install (without containers) | `pip install -r requirements.txt && pip install --no-deps .` |
| Start command | `uvicorn --factory shopstack_api.main:create_app --host 0.0.0.0 --port 8000` (the image's default command) |
| Release step | `python -m shopstack_api migrate` once per release, before rollout (a hook Job in the Helm chart) |
| Kubernetes | Helm chart `oci://ghcr.io/gopal-devops-labs/charts/shopstack-api` ([chart/README.md](chart/README.md)) |
| Liveness / readiness | `/healthz` / `/readyz` (probe `timeoutSeconds` of 3 or more) |
| Metrics | `/metrics` on port 8000 |
| Logs | JSON on stdout |
| Secrets | `DATABASE_URL`, `ADMIN_API_KEY` (or `*_FILE`) |
| Required settings | `DATABASE_URL` (PostgreSQL for more than one copy) |
| Writable disk | None with PostgreSQL. SQLite needs its data folder. |
| Scaling | Horizontal, one uvicorn worker per process/container |
| Shutdown | SIGTERM, then graceful drain |
| Post-deploy check | `python scripts/smoke_test.py --url ...` (read-only; `--write` places a test order) |
| Consumers | `shopstack-web` (pins `contract/openapi.json` from a release tag) |

## Versioning and releases

- [Semantic Versioning](https://semver.org/) on git tags (`v1.0.0`), recorded in [CHANGELOG.md](CHANGELOG.md). The version is in `pyproject.toml` and `shopstack_api/__init__.py`; the pipeline also injects `APP_VERSION` and `GIT_SHA` into the image.
- The release version and the URL version are different things: `v1.4.2` of this service still serves `/api/v1`. Only a breaking contract change needs `/api/v2` and a new major version.
- **Deploy order:** API before web. A new web release may rely on a field that only the new API has; an older web release must keep working with the new API (that is what "backward compatible" means here).
- **CI (milestone 3):** every pull request and push to `main` runs [`.github/workflows/ci.yml`](.github/workflows/ci.yml), built from the shared library [`shopstack-ci`](https://github.com/gopal-devops-labs/shopstack-ci) (`@v1`): ruff, pip-audit, pytest on SQLite and PostgreSQL 17, the contract check, an oasdiff breaking-change check against `main` (pull requests), gitleaks, actionlint, ShellCheck, then hadolint, one image build, a Trivy gate and `scripts/ci_image_smoke.sh` against the image. The `chart` job (milestone 4) lints, renders, validates (kubeconform) and scans (Trivy) the Helm chart and fails a pull request that changes it without raising its version. Pushes to `main` publish `ghcr.io/gopal-devops-labs/shopstack-api:sha-<7>` with an SBOM attestation and a keyless cosign signature; there is no `latest` tag. A new chart version is published to `oci://ghcr.io/gopal-devops-labs/charts/shopstack-api` and signed.
- **Releasing:** raise the version in `pyproject.toml` and `shopstack_api/__init__.py`, move the CHANGELOG entries under `## [X.Y.Z] - date`, commit, then push a tag `vX.Y.Z`. [`release.yml`](.github/workflows/release.yml) refuses a tag that doesn't match, then publishes `X.Y.Z` and `X.Y`, signs, attests and creates the GitHub Release with the SBOM. How to verify an image: [shopstack-ci README](https://github.com/gopal-devops-labs/shopstack-ci#verifying-an-image).

## Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| `make setup` fails with `python3.13: No such file` | `make setup PYTHON=python3.12`. |
| `test_committed_contract_matches_the_code` fails | You changed routes or schemas. Run `make contract`, review the diff, and decide whether it is a breaking change. |
| `/readyz` says `schema_not_migrated` | `make migrate` with the same `DATABASE_URL`. |
| `/readyz` says `database_unreachable` or `database_timeout` | Check `DATABASE_URL`, network path, firewall or security group, and that the database runs. The startup log shows the URL with the password masked. |
| Admin calls return 503 `admin_disabled` / 401 | `ADMIN_API_KEY` isn't set / the `X-API-Key` header doesn't match. |
| Every call is slow or fails at random | `CHAOS_LATENCY_MS` / `CHAOS_ERROR_RATE` are on (startup warning). |
| `database is locked` with SQLite | One writer at a time. Use PostgreSQL for more than one process. |
| Port 8000 in use | `API_PORT=8001 make run`. |

## Design decisions and limits

- **Readiness checks the database, with a time limit** and one check at a time (found by freezing the database during validation).
- **SQLAlchemy is held below 2.1** because the OpenTelemetry SQLAlchemy instrumentation doesn't support 2.1 yet; without the pin, database spans silently disappear.
- **Copied, not shared:** `observability.py` and the settings helpers are also in `shopstack-web`. Sharing would need a private Python package feed (Azure Artifacts ↔ AWS CodeArtifact, or Artifactory); for two services a small copy is cheaper than a coupling. Revisit if a third service needs it.
- **Not included:** customer login, carts, payments, emails, an admin UI. **Not hardened for the open internet:** no rate limiting (belongs at the gateway) and a single shared admin key (could become OIDC).

## License

Shared as is under the [MIT license](LICENSE): fork it and use it freely. It
isn't maintained for outside contributions, so issues and pull requests are
turned off.
