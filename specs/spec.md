# shopstack-api specification

> **Status: as-built.** Written on Nov 21, 2026 from the v1.0.0 code and tests, after the service was built and tested. It records what the service does today and why.
>
> **From now on this file is the source of truth for behavior.** A behavior change starts as a change here (a new or edited requirement with its acceptance criteria), reviewed before any code is written. See [Changing this spec](#10-changing-this-spec).

## Contents

1. [Purpose and scope](#1-purpose-and-scope)
2. [Context](#2-context)
3. [Domain model and rules](#3-domain-model-and-rules)
4. [Functional requirements](#4-functional-requirements)
5. [Non-functional requirements](#5-non-functional-requirements)
6. [Interfaces](#6-interfaces)
7. [Out of scope](#7-out-of-scope)
8. [Decisions on questions found while writing this spec](#8-decisions-on-questions-found-while-writing-this-spec)
9. [Traceability](#9-traceability)
10. [Changing this spec](#10-changing-this-spec)

## 1. Purpose and scope

`shopstack-api` is the middle tier of ShopStack, a small three-tier store used as the workload for DevOps and platform-engineering labs. It:

- owns the product catalog, stock levels, orders and the database schema
- is the **only** component that talks to the database
- records an `order.placed` event for every order, for a separate relay to publish later

The service must behave the same on a laptop, in a container, on a VM and on Kubernetes, configured only through environment variables.

It must also run unchanged on the cloud platforms, **Azure first and AWS second**, with each platform's managed services supplied only through configuration:

| Need | Azure (first) | AWS (second) |
| --- | --- | --- |
| Kubernetes | Azure Kubernetes Service (AKS) | Amazon EKS |
| PostgreSQL | Azure Database for PostgreSQL (Flexible Server) | Amazon RDS for PostgreSQL |
| Secrets | Azure Key Vault (Secrets Store CSI driver) | AWS Secrets Manager (Secrets Store CSI driver) |
| Container registry | Azure Container Registry | Amazon ECR |
| Monitoring | Azure Monitor (managed Prometheus, Application Insights) | Amazon CloudWatch (Amazon Managed Service for Prometheus, X-Ray) |

The code has no cloud SDK or cloud-specific logic. A cloud database is just a `DATABASE_URL` (CFG-03). Cloud secrets reach the service as files through `NAME_FILE` (CFG-01). Metrics and traces leave through the standard `/metrics` endpoint and OTLP (OPS-04, OPS-07). The cloud resources themselves belong in the platform repos (`shopstack-azure`, then `shopstack-aws`), not here.

## 2. Context

| Who | Uses the API for |
| --- | --- |
| `shopstack-web` (the web tier) | Browsing products, placing orders and showing order history, through `/api/v1`. It depends only on [`contract/openapi.json`](../contract/openapi.json). |
| Operators and admin scripts | Creating and updating products with the admin key. |
| The platform (Compose, Kubernetes, load balancers, Prometheus) | Health and readiness probes, `/version`, `/metrics`, and the `migrate` and `seed` commands. |
| A future outbox relay (milestone 9) | Reading `outbox_events` and publishing them to Kafka. |

Design decisions behind this split are recorded in the `shopstack` repo: ADR 0001 (one repository per deployable), ADR 0002 (API contract and contract tests) and ADR 0003 (database schema owned by the API).

## 3. Domain model and rules

| Entity | Key rules |
| --- | --- |
| **Product** | `sku` is unique and can't be changed after creation. Price is stored as whole **cents** (integer), never as a float. `price_cents >= 0` and `stock >= 0` are enforced by database constraints. `in_stock` is derived: `stock > 0`. |
| **Order** | Belongs to a `customer_email`, which is stored trimmed and lower-cased. `status` is always `PLACED`: there is no order lifecycle in the lab (decision Q8). `total_cents` is the sum of the lines. |
| **Order item** | **Snapshots** the product's name and unit price at the time of the order, so later catalog changes don't rewrite past orders. `quantity > 0` is enforced by the database. |
| **Outbox event** | Written in the **same transaction** as its order (transactional outbox), so an order can't exist without its event or the reverse. `published_at` stays empty until a relay publishes it. |

All timestamps are stored and returned in UTC. All money is in a **single currency, US dollars (USD)** (decision Q6).

## 4. Functional requirements

Each requirement has an ID. "Verified by" names the test in `tests/` that proves it. **Untested** means the behavior exists in the code but no test checks it (see [section 9](#9-traceability)).

### 4.1 Catalog (`PRD`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| PRD-01 | `GET /api/v1/products` returns products ordered by id, at most 100. Products beyond 100 are left out without notice. There's no pagination (decision Q3). | `test_list_products_returns_seeded_catalog` (the 100 limit is untested) |
| PRD-02 | Each product has `id`, `sku`, `name`, `description`, `price` (USD as a JSON number with 2 decimal places, decision Q5), `stock`, `in_stock`, `created_at` and `updated_at` (UTC, with time zone). | `test_list_products_returns_seeded_catalog`, `test_real_responses_match_the_contract` |
| PRD-03 | `?q=` searches product names and SKUs, case-insensitive substring match, up to 100 characters. `%`, `_` and `\` are matched literally, not as wildcards. | `test_search_by_name_or_sku` (the length limit is in the contract only) |
| PRD-04 | `GET /api/v1/products/{id}` returns one product, or 404 `not_found` with the message `product {id} not found`. | `test_get_product` |

### 4.2 Admin (`ADM`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| ADM-01 | Creating and updating products requires an `X-API-Key` header equal to `ADMIN_API_KEY`, compared in constant time. A missing or wrong key returns 401 `unauthorized`. | `test_admin_requires_valid_key`, `test_update_requires_key_and_existing_product` |
| ADM-02 | If `ADMIN_API_KEY` isn't set, the admin endpoints return 503 `admin_disabled` (they fail closed). | `test_admin_disabled_without_key` |
| ADM-03 | `POST /api/v1/products` creates a product and returns 201. Rules: `sku` matches `^[A-Z0-9][A-Z0-9-]{2,39}$`; `name` is 1–120 characters; `description` is up to 1,000 (default empty); `price` is 0–100,000 with at most 2 decimal places; `stock` is 0–1,000,000 (default 0). Unknown fields are rejected. Leading and trailing spaces are trimmed. | `test_create_product`, `test_create_product_validation` |
| ADM-04 | Creating a product with an existing SKU returns 409 `conflict`. | `test_duplicate_sku_conflicts` |
| ADM-05 | `PATCH /api/v1/products/{id}` changes only the fields sent (`name`, `description`, `price`, `stock`) with the same rules as ADM-03. Fields not sent keep their values. The SKU can't be changed (sending `sku` returns 422). An unknown id returns 404. | `test_update_product`, `test_update_requires_key_and_existing_product` (rejecting `sku` is untested) |
| ADM-06 | **Planned (approved Nov 21, 2026, not implemented yet).** A `PATCH` that would change nothing (an empty body `{}`, or only `null` values) returns 422 `validation_failed` with the message `Nothing to update: send at least one of name, description, price, stock`. Decision Q4. | To be written: `test_empty_update_is_rejected` |

### 4.3 Orders (`ORD`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| ORD-01 | `POST /api/v1/orders` takes `customer_email` (up to 254 characters, a basic email pattern, trimmed and lower-cased) and 1–20 `items`, each with `product_id` > 0 and `quantity` 1–10. Unknown fields are rejected. | `test_order_validation`, `test_place_order` |
| ORD-02 | If the same product appears more than once, its lines are merged into one line with the quantities added up. The 1–10 limit applies to each line as sent, not to the merged total, which is limited only by stock (decision Q2). | `test_same_product_twice_becomes_one_line` |
| ORD-03 | An order is **all or nothing**. If any line has too little stock, the response is 409 `insufficient_stock` with that `product_id` and the `available` quantity, and no stock is reserved for any line. | `test_insufficient_stock_rejects_whole_order`, `test_out_of_stock_product` |
| ORD-04 | An unknown product returns 404 `not_found`, and nothing is reserved. | `test_unknown_product` |
| ORD-05 | Stock is never oversold, even when orders arrive at the same time. Each line is reserved with one conditional update (`stock >= qty`), and rows are locked in id order so concurrent orders can't deadlock. | `test_concurrent_orders_never_oversell` (10 buyers, 3 units: exactly 3 succeed) |
| ORD-06 | A successful order returns 201 with `id`, `customer_email`, `status` (`PLACED`), `total`, `created_at` and `items` (`product_id`, `product_name`, `quantity`, `unit_price`, `line_total`). Names and prices are snapshots (section 3). | `test_place_order` (snapshot after a later rename is untested) |
| ORD-07 | `GET /api/v1/orders/{id}` returns one order, or 404. | `test_get_and_list_orders` |
| ORD-08 | `GET /api/v1/orders?email=` (required, 3–254 characters) returns that customer's orders, newest first, at most 50, with no pagination (decision Q3). The email match ignores case and surrounding spaces. Anyone who knows the email can read these orders: sign-in is out of scope for the lab (decision Q1). | `test_get_and_list_orders` (the 50 limit is untested) |

### 4.4 Order events (`EVT`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| EVT-01 | Every placed order writes exactly one `order.placed` outbox event in the same transaction. The payload has `order_id`, `customer_email`, `total_cents`, `items` (`product_id`, `quantity`) and `placed_at`. `published_at` is empty. | `test_place_order` |
| EVT-02 | The API never connects to Kafka. Publishing is the job of a separate relay. | By design (no Kafka dependency in `pyproject.toml`) |

### 4.5 Errors (`ERR`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| ERR-01 | Every error response is JSON with `error` (a stable code) and `message` (human-readable). Clients branch on `error`, never on `message`. The codes are `not_found`, `conflict`, `insufficient_stock`, `validation_failed`, `unauthorized`, `admin_disabled`, `chaos_injected`, `http_error` and `internal_error`. | `test_contract_documents_the_real_error_shapes`, `test_unknown_route_returns_json_404` |
| ERR-02 | Invalid input returns 422 `validation_failed` with a `details` list, one entry per problem. | `test_create_product_validation`, `test_real_responses_match_the_contract` |
| ERR-03 | An unexpected error returns 500 `internal_error` with a generic message. Details go to the logs only, never to the client. | Untested |

### 4.6 Operations (`OPS`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| OPS-01 | `GET /healthz` (liveness) returns 200 whenever the process is up. It never touches the database. | `test_healthz` |
| OPS-02 | `GET /readyz` returns 200 with `schema_revision` when the database answers and the schema is migrated. Otherwise it returns 503 `not_ready` with a `reason`: `schema_not_migrated`, `database_unreachable`, `database_timeout` or `previous_check_still_running`. The check has a time limit (`READINESS_TIMEOUT_SECONDS`, default 2), and only one runs at a time. Any migrated revision counts as ready, so old and new versions both stay ready during a rolling update. | `test_readyz_reports_schema_revision`, `test_readyz_not_ready_before_migration`, `test_readyz_not_ready_when_database_unreachable`, `test_readyz_does_not_hang_when_database_hangs` |
| OPS-03 | `GET /version` returns `service`, `version`, `git_sha`, `build_time`, `environment` and `host`. | `test_version` |
| OPS-04 | `GET /metrics` serves Prometheus metrics: `http_requests_total{method,route,status}`, `http_request_duration_seconds`, `http_requests_in_flight`, `shopstack_build_info`, `shopstack_orders_placed_total`, `shopstack_order_failures_total{reason}` and `shopstack_order_value_cents_total`. Routes are recorded as templates (`/api/v1/products/{product_id}`), never raw paths. | `test_metrics_use_route_templates`, `test_order_metrics` |
| OPS-05 | Every response carries `X-Request-ID`, `X-Served-By`, `X-App-Version` and the security headers in NFR-SEC-04. An incoming `X-Request-ID` is reused only if it matches `^[A-Za-z0-9._-]{1,64}$`; otherwise a new one is generated. | `test_response_headers`, `test_request_id_is_propagated_or_replaced` |
| OPS-06 | Logs are JSON (or text with `LOG_FORMAT=text`), one line per request, and include the request ID. Requests to `/healthz`, `/readyz` and `/metrics` aren't logged. Paths are logged without the query string. | Untested |
| OPS-07 | With `OTEL_ENABLED=true`, HTTP requests and SQL queries produce OpenTelemetry spans, sent over OTLP. Probes and metrics are excluded. | `test_tracing_creates_http_and_sql_spans` |
| OPS-08 | Fault injection for drills: `CHAOS_LATENCY_MS` adds delay and `CHAOS_ERROR_RATE` fails that fraction of requests with 503 `chaos_injected`. It applies to `/api/v1` only, never to probes or metrics. It's off by default, and a warning is logged at startup when it's on. | `test_chaos_error_rate_affects_business_endpoints_only`, `test_chaos_latency`, `test_chaos_503_matches_the_contract` |
| OPS-09 | `DOCS_ENABLED` (default `true`) turns `/docs` and `/openapi.json` on or off. | `test_docs_can_be_disabled` |

### 4.7 Configuration (`CFG`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| CFG-01 | Every setting comes from an environment variable. For any setting, `NAME_FILE` (a path to a file) takes priority over `NAME`. If `NAME_FILE` is set but can't be read, the service refuses to start. | `test_secret_from_file_wins`, `test_missing_secret_file_is_an_error` |
| CFG-02 | Invalid settings (wrong type, out of range, unknown choice) stop the service with a clear message. `python -m shopstack_api check-config` validates settings without starting and exits with code 2 on errors. | `test_invalid_settings_are_rejected`, `test_cli_reports_config_errors` |
| CFG-03 | `DATABASE_URL` must be SQLite or PostgreSQL (default `sqlite:///./data/shopstack.db`). `postgres://` and `postgresql://` URLs are accepted as cloud consoles give them out. The URL is logged only with the password masked. | `test_defaults`, `test_database_url_normalization_and_masking` |

### 4.8 Database, migrations and seed data (`DB`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| DB-01 | The schema is managed only by Alembic migrations, and the models and migrations never drift apart. | `test_migrations_match_models` |
| DB-02 | Migrations can be reversed (downgrade to empty, then upgrade again). | `test_downgrade_and_upgrade_again` |
| DB-03 | Migrations run as a separate command (`python -m shopstack_api migrate`), never when the API starts. Running it twice is safe. `migrate --sql` prints the SQL for review instead of running it. | `test_cli_migrate_and_seed_are_idempotent`, `test_cli_prints_migration_sql` |
| DB-04 | `python -m shopstack_api seed` adds the 8 sample products. Running it again adds nothing. | `test_cli_migrate_and_seed_are_idempotent` |
| DB-05 | The same code and migrations work on SQLite and PostgreSQL. | The whole test suite on SQLite (`make test`) and on PostgreSQL (`make test-postgres`) |
| DB-06 | For SQLite, the database folder is created if it's missing. | `test_migrate_creates_missing_sqlite_folder` |

### 4.9 API contract (`CTR`)

| ID | Requirement | Verified by |
| --- | --- | --- |
| CTR-01 | `contract/openapi.json` is generated from the code, committed, and must match the code. | `test_committed_contract_matches_the_code` |
| CTR-02 | Real responses, including errors, admin answers and fault-injection 503s, match the contract. | `test_real_responses_match_the_contract`, `test_admin_responses_match_the_contract`, `test_chaos_503_matches_the_contract`, `test_checker_catches_drift` |
| CTR-03 | Breaking contract changes need a new major version and `/api/v2`, or an expand-and-contract sequence. Additive changes are minor releases. | Pull request checklist (an automated breaking-change check is planned for milestone 3) |

## 5. Non-functional requirements

| ID | Requirement |
| --- | --- |
| NFR-SEC-01 | No secrets in code, images or logs. Secrets come from `NAME_FILE` or `NAME` at runtime (CFG-01), and the database password is masked in logs (CFG-03). |
| NFR-SEC-02 | All database access uses parameterized queries through the ORM. User search input can't act as a SQL wildcard (PRD-03). |
| NFR-SEC-03 | All input is validated at the edge: unknown fields are rejected, and every string has a length limit and every number a range (ADM-03, ORD-01). |
| NFR-SEC-04 | Every response sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Cache-Control: no-store`. |
| NFR-SEC-05 | The container image runs as a non-root user (uid 10001) and has no build tools or pip. Container hardening is defined in `shopstack-containers`. |
| NFR-REL-01 | PostgreSQL connections time out after 5 s. Queries are cancelled by the server after `DB_STATEMENT_TIMEOUT_MS` (default 5,000; 0 means no limit). Dead connections are detected before use (pre-ping), and connections are replaced after 30 minutes. |
| NFR-REL-02 | On SIGTERM the service stops accepting new requests and finishes in-flight ones (Uvicorn graceful shutdown, 20 s in the container image). |
| NFR-REL-03 | Migrations must stay backward compatible with the previous release (expand first, contract later), because old and new versions run side by side during a rolling update (OPS-02). |
| NFR-PORT-01 | Configuration only through environment variables or `*_FILE` files. No cloud SDK is needed to run. |
| NFR-OBS-01 | Every request can be followed end to end through its request ID (OPS-05), and optionally its trace (OPS-07). |
| NFR-PERF-01 | **No performance targets for the lab** (decision Q7). Canary analysis in milestone 5 compares the new version's error rate with the stable version's, so it doesn't need a fixed target. |

## 6. Interfaces

| Interface | Where it's specified |
| --- | --- |
| HTTP API | [`contract/openapi.json`](../contract/openapi.json) (OpenAPI 3.1, the machine-readable source for paths, fields and error shapes) |
| Command line | `python -m shopstack_api migrate [--sql] [--revision]`, `seed`, `check-config`, `openapi [--output]` |
| Settings | Environment variables: see the README's [Configuration](../README.md#configuration) section |
| Database | Alembic migrations in `shopstack_api/migrations/versions/` |
| Events | `outbox_events` rows (EVT-01) |

## 7. Out of scope

Out of scope for the lab. These aren't bugs. The lab's focus is the DevOps toolset and its implementation, not store features.

- customer accounts and sign-in, and limiting each customer to their own orders (decision Q1)
- carts, payments, emails, an admin UI
- an order lifecycle: changing an order's status or cancelling it (every order stays `PLACED`, decision Q8)
- deleting products
- pagination (decision Q3)
- performance targets (decision Q7)
- publishing events to Kafka (a separate relay, planned for milestone 9)
- rate limiting and TLS (they belong at the gateway or ingress)
- multiple currencies (USD only, decision Q6)

## 8. Decisions on questions found while writing this spec

These came up while turning the code into requirements. Decided on Nov 21, 2026. "Keep" means the current behavior is now intended and written into the requirements. "Change" means a new requirement, implemented spec first, then code.

| # | Question | Decision | Where it's recorded |
| --- | --- | --- | --- |
| Q1 | **Who may read an order?** Anyone can read any order by id, or all of a customer's orders by email (OWASP API1, broken object-level authorization). | **Keep** for the lab, documented as out of scope. Sign-in may be considered later; the lab's focus is the DevOps toolset. | ORD-08, section 7 |
| Q2 | **Is the quantity limit per line or per product?** | **Keep:** 1–10 per line as sent. A merged line (ORD-02) has no limit other than stock; 20 lines of the same product give 200 units. | ORD-02 |
| Q3 | **What happens when a list is longer than its limit?** | **Keep:** products stop at 100 and orders at 50, with no pagination and no sign that results were cut off. | PRD-01, ORD-08, section 7 |
| Q4 | **Should an empty update be an error?** | **Change:** return 422 "nothing to update". The 422 response is already documented for this route, so `openapi.json` should not change, but a request that used to succeed will now fail: note it in the CHANGELOG and release as a minor version. | ADM-06 (planned) |
| Q5 | **Should money be a JSON number?** | **Keep:** prices and totals stay JSON numbers (`89.99`). Changing this would break the contract. | PRD-02 |
| Q6 | **Which currency?** | **Single currency, USD.** | Section 3, section 7 |
| Q7 | **What are the performance targets?** | **None for the lab.** | NFR-PERF-01, section 7 |
| Q8 | **What is the order lifecycle?** | **`PLACED` only** for the lab. | Section 3, section 7 |

## 9. Traceability

**Requirements without a test** (behavior exists, nothing checks it):

| Requirement | Missing test |
| --- | --- |
| PRD-01 | List stops at 100 products |
| PRD-03 | `q` longer than 100 characters returns 422 |
| ADM-05 | `PATCH` with `sku` returns 422 |
| ORD-06 | An order keeps the old name and price after the product changes |
| ORD-08 | List stops at 50 orders |
| ERR-03 | Unexpected error returns a generic 500 and logs the details |
| OPS-06 | Request log line contents, including no query string |
| NFR-REL-01 | Statement timeout cancels a slow query (PostgreSQL only) |

**Planned requirements** (approved, not implemented yet):

| Requirement | Test to write with the code |
| --- | --- |
| ADM-06 | `test_empty_update_is_rejected` |

**Tests without a requirement:** none. Each of the 54 tests maps to at least one requirement above.

## 10. Changing this spec

1. **Start with the spec.** Add or change requirements, with new IDs for new behavior. Never reuse an ID. Update the acceptance criteria and, if needed, section 8.
2. **For larger work** (a new feature or a milestone), add a folder `specs/<feature>/` with `plan.md` (technical approach) and `tasks.md` (small, checkable steps).
3. **Get the spec reviewed** before writing code. The pull request links the requirement IDs it implements.
4. **Every new requirement gets a test,** named in "Verified by". If the HTTP contract changes, update `contract/openapi.json` in the same pull request (CTR-01).
