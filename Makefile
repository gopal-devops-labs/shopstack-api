# shopstack-api developer commands. Run `make help` for the list.
# Platform work (Docker, Kubernetes, Terraform, Ansible, pipelines) lives in the
# platform projects, except the Dockerfile, which arrives here in Project 1.

PYTHON ?= python3.13
VENV   := .venv
BIN    := $(VENV)/bin
API_URL ?= http://localhost:8000

.DEFAULT_GOAL := help
.PHONY: help setup lock lint format test test-postgres contract contract-check migrate migrate-sql seed run smoke smoke-write clean

help: ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-15s %s\n", $$1, $$2}'

setup: ## Create .venv and install the service plus test tools
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip
	$(BIN)/pip install -r requirements.txt -r requirements-dev.txt
	$(BIN)/pip install --no-deps -e .
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example")

lock: ## Re-pin dependency versions (after changing pyproject.toml)
	./scripts/lock_requirements.sh

lint: ## Lint and check formatting
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

format: ## Fix lint issues and format the code
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

test: ## Run all tests (SQLite)
	$(BIN)/pytest

test-postgres: ## Run all tests against PostgreSQL (set TEST_DATABASE_URL)
	@test -n "$(TEST_DATABASE_URL)" || (echo "Set TEST_DATABASE_URL=postgresql://user:pass@host:5432/db" && exit 1)
	TEST_DATABASE_URL=$(TEST_DATABASE_URL) $(BIN)/pytest

contract: ## Regenerate contract/openapi.json after changing the API (commit the diff)
	$(BIN)/python -m shopstack_api openapi --output contract/openapi.json

contract-check: ## Fail if contract/openapi.json is out of date
	$(BIN)/pytest -q tests/test_api_contract.py

migrate: ## Apply database migrations (uses DATABASE_URL)
	$(BIN)/python -m shopstack_api migrate

migrate-sql: ## Print migration SQL without running it
	$(BIN)/python -m shopstack_api migrate --sql

seed: ## Load the sample catalog
	$(BIN)/python -m shopstack_api seed

run: ## Migrate, seed and run the API on :8000
	./scripts/run_local.sh

smoke: ## Read-only smoke test against API_URL
	$(BIN)/python scripts/smoke_test.py --url $(API_URL)

smoke-write: ## Smoke test that also places a test order
	$(BIN)/python scripts/smoke_test.py --url $(API_URL) --write

clean: ## Remove caches and the local SQLite database
	rm -rf .pytest_cache .ruff_cache data build *.egg-info
	find . -name __pycache__ -type d -prune -not -path "./$(VENV)/*" -exec rm -rf {} +
