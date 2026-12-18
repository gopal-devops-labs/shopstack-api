"""Database engine. The same code talks to SQLite (local runs, unit tests) and
PostgreSQL (containers, VMs, Azure Database for PostgreSQL, Amazon RDS)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url


def normalize_database_url(url: str) -> str:
    """Cloud consoles hand out postgres:// or postgresql:// URLs. SQLAlchemy needs
    the driver name, so point those at psycopg (version 3)."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def describe_database(url: str) -> str:
    """The URL with the password masked: safe to log."""
    return make_url(normalize_database_url(url)).render_as_string(hide_password=True)


def backend_name(url: str) -> str:
    return make_url(normalize_database_url(url)).get_backend_name()


def ensure_sqlite_directory(url: str) -> None:
    """SQLite creates the database file but not its folder (e.g. ./data/)."""
    parsed = make_url(normalize_database_url(url))
    database = parsed.database
    if (
        parsed.get_backend_name() == "sqlite"
        and database
        and database != ":memory:"
        and not database.startswith("file:")
    ):
        Path(database).parent.mkdir(parents=True, exist_ok=True)


def create_db_engine(url: str, pool_size: int = 5, statement_timeout_ms: int = 5000) -> Engine:
    url = normalize_database_url(url)
    parsed = make_url(url)

    if parsed.get_backend_name() == "sqlite":
        ensure_sqlite_directory(url)
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 10})

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - runs on every connect
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")  # SQLite ignores foreign keys unless asked
            cursor.execute("PRAGMA journal_mode=WAL")  # readers don't block the single writer
            cursor.close()

        return engine

    return create_engine(
        url,
        pool_size=pool_size,
        max_overflow=pool_size,
        pool_pre_ping=True,  # drop connections the server or a firewall closed
        pool_recycle=1800,  # managed databases and load balancers close idle connections
        connect_args={
            "connect_timeout": 5,
            # The server cancels any query running longer than this (0 = no limit).
            "options": f"-c statement_timeout={statement_timeout_ms}",
        },
    )


# How long the readiness check waits for a lock on alembic_version before giving up.
READINESS_LOCK_TIMEOUT_MS = 500
LOCK_NOT_AVAILABLE = "55P03"  # PostgreSQL SQLSTATE for lock_timeout


class SchemaLockedError(Exception):
    """The schema revision couldn't be read because another session holds a lock on
    alembic_version (usually a migration in progress). The database itself answered."""


def ping(engine: Engine) -> str | None:
    """Readiness check. Returns the schema revision, or None if the schema has not
    been migrated yet. Raises SchemaLockedError if a lock on alembic_version blocks the read,
    and any other error if the database cannot be reached."""
    with engine.connect() as conn:
        if engine.dialect.name == "postgresql":
            # Don't queue behind a migration's lock until the statement timeout: answer quickly.
            conn.execute(text(f"SET LOCAL lock_timeout = {READINESS_LOCK_TIMEOUT_MS}"))
        try:
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        except Exception as exc:  # noqa: BLE001 - table missing means "not migrated", checked below
            if getattr(getattr(exc, "orig", None), "sqlstate", None) == LOCK_NOT_AVAILABLE:
                raise SchemaLockedError from exc
            conn.rollback()
            conn.execute(text("SELECT 1"))
            return None
