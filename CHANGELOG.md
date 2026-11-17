# Changelog

All notable changes to shopstack-api. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- `LICENSE`: all rights reserved (published for viewing as a portfolio). Author and license file declared in `pyproject.toml`.

## [1.0.0] - 2026-11-16

First release as its own repository. Before this, the API lived in `services/api` of the `shopstack` repo (version 0.1.0).

### Added
- `contract/openapi.json`: the published API contract, generated from the code and committed. `make contract` regenerates it; a test fails when it is out of date.
- `python -m shopstack_api openapi [--output FILE]` prints the contract.
- Provider-side contract tests: real responses, including errors, are validated against the contract.
- Service-only `scripts/run_local.sh` and `scripts/smoke_test.py`.

### Fixed
- The contract now documents the error bodies the API really sends: `ValidationErrorOut` for 422 (was FastAPI's default `{"detail": [...]}`, which the API never returned), `InsufficientStockOut` for 409 on `POST /orders`, and 503 on every `/api/v1` route (fault injection). Response bodies themselves did not change.
