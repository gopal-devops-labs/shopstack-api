# shopstack-api developer commands. Run `make help` for the list.
# Platform work (Kubernetes, Terraform, Ansible, pipelines) lives in the platform
# projects. The one exception is the Dockerfile: the image is this repo's release artifact.

PYTHON ?= python3.13
VENV   := .venv
BIN    := $(VENV)/bin
API_URL ?= http://localhost:8000

# Container image (make image / image-scan / image-run)
IMAGE      ?= shopstack-api
IMAGE_TAG  ?= dev
VERSION    := $(shell sed -n 's/^__version__ = "\(.*\)"/\1/p' shopstack_api/__init__.py)
GIT_SHA    := $(shell git rev-parse --short HEAD 2>/dev/null || echo unknown)
BUILD_TIME := $(shell date -u +%Y-%m-%dT%H:%M:%SZ)

.DEFAULT_GOAL := help
.PHONY: help setup lock lint format test test-postgres contract contract-check migrate migrate-sql seed run smoke smoke-write image image-scan image-run clean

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

image: ## Build the container image (default IMAGE:IMAGE_TAG = <service>:dev)
	docker build -t $(IMAGE):$(IMAGE_TAG) \
	  --build-arg APP_VERSION=$(VERSION) --build-arg GIT_SHA=$(GIT_SHA) --build-arg BUILD_TIME=$(BUILD_TIME) .

image-scan: ## Scan the image with Trivy (fails on fixable HIGH/CRITICAL)
	trivy image --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 $(IMAGE):$(IMAGE_TAG)

image-run: ## Run the image on :8000 with SQLite in a named volume (migrates and seeds first)
	docker volume create shopstack-api-data >/dev/null
	docker run --rm -v shopstack-api-data:/app/data $(IMAGE):$(IMAGE_TAG) python -m shopstack_api migrate
	docker run --rm -v shopstack-api-data:/app/data $(IMAGE):$(IMAGE_TAG) python -m shopstack_api seed
	docker run --rm -p 8000:8000 -v shopstack-api-data:/app/data -e LOG_FORMAT=text $(IMAGE):$(IMAGE_TAG)

clean: ## Remove caches and the local SQLite database
	rm -rf .pytest_cache .ruff_cache data build *.egg-info
	find . -name __pycache__ -type d -prune -not -path "./$(VENV)/*" -exec rm -rf {} +
