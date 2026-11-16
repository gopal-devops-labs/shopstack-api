"""Schema migrations with Alembic.

Migrations run as their own step (`python -m shopstack_api migrate`), never as a
side effect of starting the API. A pipeline stage, a Kubernetes Job, a Helm hook
or an Ansible task runs them once per release, before the new version rolls out.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from .db import ensure_sqlite_directory, normalize_database_url

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(database_url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Config values go through configparser, where % is special (URL-encoded passwords use it).
    cfg.set_main_option("sqlalchemy.url", normalize_database_url(database_url).replace("%", "%%"))
    return cfg


def upgrade(database_url: str, revision: str = "head", sql_only: bool = False) -> None:
    """Apply migrations. With sql_only=True, print the SQL instead (for DBA review)."""
    if not sql_only:
        ensure_sqlite_directory(database_url)
    command.upgrade(alembic_config(database_url), revision, sql=sql_only)


def downgrade(database_url: str, revision: str) -> None:
    command.downgrade(alembic_config(database_url), revision)


def head_revision() -> str:
    return ScriptDirectory.from_config(alembic_config("sqlite://")).get_current_head()
