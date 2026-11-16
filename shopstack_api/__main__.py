"""Operational commands for the API tier.

    python -m shopstack_api migrate          apply database migrations
    python -m shopstack_api migrate --sql    print the migration SQL (DBA review)
    python -m shopstack_api seed             add the sample catalog (idempotent)
    python -m shopstack_api check-config     validate settings without starting
    python -m shopstack_api openapi          print the OpenAPI contract (JSON)

All commands read the same environment variables as the API (DATABASE_URL ...).
"""

from __future__ import annotations

import argparse
import sys

from .config import ConfigError, load_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m shopstack_api", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    migrate_cmd = sub.add_parser("migrate", help="apply database migrations")
    migrate_cmd.add_argument("--sql", action="store_true", help="print SQL instead of running it")
    migrate_cmd.add_argument("--revision", default="head", help="target revision (default: head)")
    sub.add_parser("seed", help="add the sample catalog")
    sub.add_parser("check-config", help="validate settings")
    openapi_cmd = sub.add_parser("openapi", help="print the OpenAPI contract as JSON")
    openapi_cmd.add_argument("--output", help="write to this file instead of stdout")
    args = parser.parse_args(argv)

    if args.command == "openapi":  # needs no settings and no database
        from .contract import openapi_json

        text = openapi_json()
        if args.output:
            with open(args.output, "w", encoding="utf-8") as handle:
                handle.write(text)
            print(f"wrote {args.output}")
        else:
            print(text, end="")
        return 0

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    from .db import create_db_engine, describe_database

    if args.command == "check-config":
        print(f"configuration OK (database: {describe_database(settings.database_url)})")
        return 0

    if args.command == "migrate":
        from .db import ping
        from .migrate import upgrade

        if args.sql:
            upgrade(settings.database_url, args.revision, sql_only=True)
            return 0
        upgrade(settings.database_url, args.revision)
        engine = create_db_engine(settings.database_url)
        print(f"migrated {describe_database(settings.database_url)} to revision {ping(engine)}")
        engine.dispose()
        return 0

    if args.command == "seed":
        from sqlalchemy.orm import Session

        from .seed import seed

        engine = create_db_engine(settings.database_url)
        with Session(engine) as session:
            added = seed(session)
        engine.dispose()
        print(f"seed complete: {added} product(s) added")
        return 0

    return 1  # pragma: no cover - argparse rejects unknown commands


if __name__ == "__main__":
    sys.exit(main())
