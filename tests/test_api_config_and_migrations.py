"""Settings, secrets from files, database URL handling, migrations and the CLI."""

import os
import subprocess
import sys
import time

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from shopstack_api.config import ConfigError, load_settings
from shopstack_api.db import backend_name, create_db_engine, describe_database, normalize_database_url
from shopstack_api.migrate import downgrade, upgrade
from shopstack_api.models import Base


def test_defaults():
    settings = load_settings({})
    assert settings.database_url.startswith("sqlite:///")
    assert settings.admin_api_key is None
    assert settings.chaos_error_rate == 0
    assert settings.otel_enabled is False


def test_secret_from_file_wins(tmp_path):
    secret = tmp_path / "admin_key"
    secret.write_text("from-file\n")
    settings = load_settings({"ADMIN_API_KEY": "from-env", "ADMIN_API_KEY_FILE": str(secret)})
    assert settings.admin_api_key == "from-file"


def test_missing_secret_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="DATABASE_URL_FILE"):
        load_settings({"DATABASE_URL_FILE": str(tmp_path / "missing")})


@pytest.mark.parametrize(
    "env",
    [
        {"DATABASE_URL": "mysql://x"},
        {"CHAOS_ERROR_RATE": "2"},
        {"CHAOS_LATENCY_MS": "abc"},
        {"DOCS_ENABLED": "maybe"},
        {"LOG_LEVEL": "LOUD"},
    ],
)
def test_invalid_settings_are_rejected(env):
    with pytest.raises(ConfigError):
        load_settings(env)


def test_database_url_normalization_and_masking():
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_database_url("sqlite:///x.db") == "sqlite:///x.db"
    assert describe_database("postgresql://app:s3cret@db.example.com:5432/shop") == (
        "postgresql+psycopg://app:***@db.example.com:5432/shop"
    )


def test_migrations_match_models(migrated):
    """Fails if someone changes models.py without writing a migration."""
    engine = create_db_engine(migrated)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == []


def test_downgrade_and_upgrade_again(migrated):
    downgrade(migrated, "base")
    engine = create_db_engine(migrated)
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    upgrade(migrated)
    assert {"products", "orders", "order_items", "outbox_events"} <= set(inspect(engine).get_table_names())
    engine.dispose()


def run_cli(*args: str, database_url: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": database_url, "LOG_FORMAT": "text"}
    return subprocess.run(  # noqa: S603 - fixed command line
        [sys.executable, "-m", "shopstack_api", *args], env=env, capture_output=True, text=True, check=False
    )


def test_cli_migrate_and_seed_are_idempotent(database_url):
    assert "migrated" in run_cli("migrate", database_url=database_url).stdout
    assert "migrated" in run_cli("migrate", database_url=database_url).stdout
    assert "8 product(s) added" in run_cli("seed", database_url=database_url).stdout
    assert "0 product(s) added" in run_cli("seed", database_url=database_url).stdout


def test_migrate_creates_missing_sqlite_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # like the default ./data/shopstack.db on a fresh checkout
    upgrade("sqlite:///./data/nested/shop.db")
    assert (tmp_path / "data" / "nested" / "shop.db").exists()


def test_cli_prints_migration_sql(database_url):
    result = run_cli("migrate", "--sql", database_url=database_url)
    assert result.returncode == 0
    assert "CREATE TABLE products" in result.stdout


def test_cli_reports_config_errors(database_url):
    result = run_cli("check-config", database_url="mysql://nope")
    assert result.returncode == 2
    assert "configuration error" in result.stderr


def test_statement_timeout_cancels_slow_query(database_url):
    """NFR-REL-01: PostgreSQL cancels a query that runs longer than DB_STATEMENT_TIMEOUT_MS."""
    if backend_name(database_url) != "postgresql":
        pytest.skip("statement_timeout is a PostgreSQL setting; run `make test-postgres`")
    engine = create_db_engine(database_url, statement_timeout_ms=200)
    try:
        with engine.connect() as conn:
            start = time.perf_counter()
            with pytest.raises(OperationalError, match="statement timeout"):
                conn.execute(text("SELECT pg_sleep(3)"))
            assert time.perf_counter() - start < 2
    finally:
        engine.dispose()
