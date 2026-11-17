"""Operational CLI: ``eduintel migrate-clickhouse`` and ``eduintel create-superadmin``."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import os
import sys
import tarfile
import tempfile
from pathlib import Path

from sqlalchemy import select

from eduintel import models as _models  # noqa: F401
from eduintel import synthetic
from eduintel.core import crypto
from eduintel.core.config import get_settings
from eduintel.core.db import Database
from eduintel.core.errors import AppError
from eduintel.core.logging import configure_logging
from eduintel.modules.identity import service as identity_service
from eduintel.modules.identity.models import User
from eduintel.modules.ingestion.storage import build_object_store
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


async def _encrypt_secrets() -> int:
    """Encrypt legacy plaintext TOTP secrets in place (idempotent)."""
    settings = get_settings()
    db = Database(settings.database_url.get_secret_value())
    converted = 0
    try:
        async with db.sessionmaker() as session:
            users = await session.scalars(select(User).where(User.mfa_secret.is_not(None)))
            for user in users:
                if user.mfa_secret and not crypto.is_encrypted(user.mfa_secret):
                    user.mfa_secret = crypto.encrypt(settings, user.mfa_secret)
                    converted += 1
            await session.commit()
    finally:
        await db.dispose()
    print(f"Encrypted {converted} TOTP secret(s).")
    return 0


async def _backup_artifacts() -> int:
    """Write every model artifact (models/ prefix) as a tar stream to stdout."""
    settings = get_settings()
    store = build_object_store(settings)
    with tempfile.TemporaryDirectory(prefix="ei-artifacts-") as tmp:
        root = Path(tmp)
        keys = await store.list_keys("models/")
        for key in keys:
            target = root / key
            target.parent.mkdir(parents=True, exist_ok=True)
            await store.download(key, target)
        with tarfile.open(fileobj=sys.stdout.buffer, mode="w|") as tar:
            for key in keys:
                tar.add(root / key, arcname=key)
    print(f"{len(keys)} artifact(s)", file=sys.stderr)
    return 0


async def _restore_artifacts() -> int:
    """Read a tar stream from stdin and put every models/ member back into the store."""
    settings = get_settings()
    store = build_object_store(settings)
    count = 0
    with tempfile.TemporaryDirectory(prefix="ei-artifacts-") as tmp:
        root = Path(tmp)
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar:
            for member in tar:
                if (
                    not member.isfile()
                    or not member.name.startswith("models/")
                    or ".." in member.name
                ):
                    continue
                handle = tar.extractfile(member)
                if handle is None:
                    continue
                target = root / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(handle.read())
                await store.put_file(member.name, target)
                count += 1
    print(f"Restored {count} artifact(s)", file=sys.stderr)
    return 0


def _generate_synthetic(out: str, seed: int, learners: int, months: int) -> int:
    files = synthetic.generate(Path(out), seed=seed, learners=learners, months=months)
    for f in files:
        print(f"{f.path}  dataset={f.dataset}  records={f.record_count}  sha256={f.sha256}")
    print("All files are SYNTHETIC. Upload them only through a source of type 'synthetic'.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eduintel")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate-clickhouse", help="Apply pending ClickHouse migrations")
    bootstrap = sub.add_parser("create-superadmin", help="Create the first super admin")
    bootstrap.add_argument("--email", required=True)
    bootstrap.add_argument("--name", required=True)
    sub.add_parser("encrypt-secrets", help="Encrypt legacy plaintext TOTP secrets")
    sub.add_parser("backup-artifacts", help="Write model artifacts as tar to stdout")
    sub.add_parser("restore-artifacts", help="Restore model artifacts from tar on stdin")
    gen = sub.add_parser("generate-synthetic", help="Write seeded synthetic JSONL files")
    gen.add_argument("--out", required=True)
    gen.add_argument("--seed", type=int, default=7)
    gen.add_argument("--learners", type=int, default=400)
    gen.add_argument("--months", type=int, default=6)
    args = parser.parse_args(argv)

    if args.command == "generate-synthetic":  # needs no settings or database
        return _generate_synthetic(args.out, args.seed, args.learners, args.months)

    if args.command in ("backup-artifacts", "restore-artifacts"):
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING)  # stdout carries the tar
    else:
        configure_logging(get_settings().log_level)
    if args.command == "migrate-clickhouse":
        return _migrate_clickhouse()
    if args.command == "encrypt-secrets":
        return asyncio.run(_encrypt_secrets())
    if args.command == "backup-artifacts":
        return asyncio.run(_backup_artifacts())
    if args.command == "restore-artifacts":
        return asyncio.run(_restore_artifacts())
    return asyncio.run(_create_superadmin(args.email, args.name))


if __name__ == "__main__":
    raise SystemExit(main())
