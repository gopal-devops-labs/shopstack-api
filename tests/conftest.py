"""Test fixtures for the API tier.

Tests use a fresh SQLite file per test. Set TEST_DATABASE_URL to a PostgreSQL
database to run the same tests against PostgreSQL (the schema is dropped and
re-created for every test, so use a throwaway database).
"""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from shopstack_api.config import Settings
from shopstack_api.db import create_db_engine
from shopstack_api.main import create_app
from shopstack_api.migrate import upgrade
from shopstack_api.models import Base
from shopstack_api.seed import seed

ADMIN_KEY = "test-admin-key"
ADMIN = {"X-API-Key": ADMIN_KEY}


def reset_database(url: str) -> None:
    engine = create_db_engine(url)
    with engine.begin() as conn:
        Base.metadata.drop_all(conn)
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    engine.dispose()


@pytest.fixture
def database_url(tmp_path) -> str:
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path}/test.db"
    reset_database(url)
    return url


@pytest.fixture
def settings(database_url) -> Settings:
    return Settings(database_url=database_url, admin_api_key=ADMIN_KEY, log_format="text", environment="test")


@pytest.fixture
def migrated(database_url) -> str:
    upgrade(database_url)
    return database_url


@pytest.fixture
def engine(migrated):
    engine = create_db_engine(migrated)
    yield engine
    engine.dispose()


@pytest.fixture
def seeded(engine):
    with Session(engine) as session:
        seed(session)
    return engine


@pytest.fixture
def make_client(settings):
    """Build a client with optional settings overrides: make_client(chaos_error_rate=1.0)."""
    clients = []

    def _make(**overrides) -> TestClient:
        client = TestClient(create_app(replace(settings, **overrides)))
        client.__enter__()
        clients.append(client)
        return client

    yield _make
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(seeded, make_client) -> TestClient:
    return make_client()
