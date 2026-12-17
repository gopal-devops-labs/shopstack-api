# ADR 0002: The API service owns the database schema

- **Status:** Accepted
- **Date:** 2026-11-16

## Context

"Three tiers" suggests three owners, but the data tier is a database server plus a schema. Someone has to own each part, and the two parts change at very different speeds.

## Decision

- **Schema (tables, migrations, seed data):** owned by this repo. Alembic migrations live here and run as a separate release step (`python -m shopstack_api migrate`) before the new API version rolls out: a Helm `pre-install,pre-upgrade` hook Job (an Argo CD PreSync hook under GitOps), a pipeline stage, or an Ansible `run_once` task. Never on API startup, where several replicas would race each other.
- **Database server (PostgreSQL instance, network, backups, credentials):** owned by the platform team: Terraform for Azure Database for PostgreSQL Flexible Server ↔ Amazon RDS for PostgreSQL in the cloud, a StatefulSet in the lab cluster, a container in this repo's Compose stack.
- **No other service touches the tables.** Other services use the API, or later the published `order.placed` events.

## Consequences

- Schema and code change in the same pull request and release, so they can't drift apart. A test fails if `models.py` changes without a matching migration.
- Migrations must be backward compatible with the previous API release, because old and new versions run side by side during a rolling update (expand first, contract in a later release). Readiness accepts any migrated revision for the same reason.
- DBAs review migrations through `migrate --sql` output; in a company, a CODEOWNERS rule on the migrations folder requests their review (see `.github/CODEOWNERS`).
- The chart's NetworkPolicy lets only the API pods and its Jobs reach the database port; in Compose the database is on a network only the API joins.
