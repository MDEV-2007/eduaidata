"""Operational CLI: ``eduintel migrate-clickhouse`` and ``eduintel create-superadmin``."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

from eduintel.core.config import get_settings
from eduintel.core.db import Database
from eduintel.core.errors import AppError
from eduintel.core.logging import configure_logging
from eduintel.modules.identity import service as identity_service
from eduintel.modules.warehouse import clickhouse


def _migrate_clickhouse() -> int:
    settings = get_settings()
    client = clickhouse.get_client(settings)
    try:
        applied = clickhouse.migrate(client)
    finally:
        client.close()
    print(f"ClickHouse migrations applied: {applied or 'none (up to date)'}")
    return 0


async def _create_superadmin(email: str, display_name: str) -> int:
    password = os.environ.get("EI_BOOTSTRAP_PASSWORD") or getpass.getpass("Password: ")
    settings = get_settings()
    db = Database(settings.database_url.get_secret_value())
    try:
        async with db.sessionmaker() as session:
            user = await identity_service.bootstrap_super_admin(
                session, email=email, display_name=display_name, password=password
            )
    except AppError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    finally:
        await db.dispose()
    print(f"Super admin created: {user.id}. Enroll MFA on first login.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eduintel")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate-clickhouse", help="Apply pending ClickHouse migrations")
    bootstrap = sub.add_parser("create-superadmin", help="Create the first super admin")
    bootstrap.add_argument("--email", required=True)
    bootstrap.add_argument("--name", required=True)
    args = parser.parse_args(argv)

    configure_logging(get_settings().log_level)
    if args.command == "migrate-clickhouse":
        return _migrate_clickhouse()
    return asyncio.run(_create_superadmin(args.email, args.name))


if __name__ == "__main__":
    raise SystemExit(main())
