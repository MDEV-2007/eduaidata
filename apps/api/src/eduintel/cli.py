"""Operational CLI: ``eduintel migrate-clickhouse`` and ``eduintel create-superadmin``."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select

from eduintel import models as _models  # noqa: F401
from eduintel import synthetic
from eduintel.backup import archival, telegram
from eduintel.backup import restore as backup_restore
from eduintel.backup import scheduler as backup_scheduler
from eduintel.backup import service as backup_service
from eduintel.core import crypto
from eduintel.core.config import Settings, get_settings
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


async def _telegram_command(settings: Settings, args: argparse.Namespace) -> int:
    client = telegram.client_from(settings)
    reg = backup_service.registry(settings)
    try:
        if args.backup_cmd == "telegram-check":
            me = await client.get_me()
            chat = await client.get_chat(settings.telegram_chat_id or "")
            print(
                f"Bot @{me.get('username')} can reach chat type={chat.get('type')} "
                f"public={'yes' if chat.get('username') else 'no'}"
            )
            if chat.get("username"):
                print("WARNING: the archive channel is public; make it private.", file=sys.stderr)
                return 1
            return 0
        if args.backup_cmd == "fetch":
            result = await archival.fetch_backup(settings, client, reg, args.backup_id)
        elif args.backup_id == "pending":
            result = {"archived": await archival.archive_pending(settings, client, reg)}
        else:
            result = await archival.archive_backup(settings, client, reg, args.backup_id)
        print(json.dumps(result, indent=2))
        return 0
    finally:
        await client.aclose()


_DEMO_SECRET = "simulator-only-not-a-credential"  # noqa: S105  (in-process simulator)


async def _sync_command(args: argparse.Namespace) -> int:
    """``sync run`` pulls the configured source; ``sync demo`` pulls a synthetic source
    from the built-in eduexport simulator (no network, synthetic data only)."""
    import httpx  # noqa: PLC0415

    from eduintel.modules.ingestion.pipeline import PipelineDeps  # noqa: PLC0415
    from eduintel.modules.sync.client import EduExportClient  # noqa: PLC0415
    from eduintel.modules.sync.engine import (  # noqa: PLC0415
        reset_source_sync,
        sync_source,
    )
    from eduintel.modules.sync.runner import run_configured  # noqa: PLC0415
    from eduintel.modules.sync.simulator import EduExportSimulator  # noqa: PLC0415
    from eduintel.modules.warehouse.gold import get_async_client  # noqa: PLC0415

    settings = get_settings()
    db = Database(settings.database_url.get_secret_value())
    if args.sync_cmd == "probe":
        # Needs only the database (contracts, source) and the export; no store, no ClickHouse.
        try:
            return await _probe(args, settings, db)
        finally:
            await db.dispose()
    deps = PipelineDeps(
        settings=settings,
        sessionmaker=db.sessionmaker,
        store=build_object_store(settings),
        clickhouse=await get_async_client(settings),
    )
    try:
        if args.sync_cmd == "run":
            run_results = await run_configured(
                deps, max_batches=args.max_batches, batch_records=args.batch_records
            )
            print(json.dumps(run_results, indent=2, default=str))
            return 0
        if args.sync_cmd == "purge":
            return await _purge(args, settings, deps)
        if args.sync_cmd == "reset":
            if args.source != args.confirm_source:
                print("--confirm-source must repeat --source exactly", file=sys.stderr)
                return 2
            removed = await reset_source_sync(deps, uuid.UUID(args.source), args.reason)
            print(f"Removed {removed} sync states; the next run re-snapshots this source.")
            return 0
        with tempfile.TemporaryDirectory(prefix="ei-sim-") as tmp:
            sim = EduExportSimulator(
                Path(tmp),
                key_id="demo",
                secret=_DEMO_SECRET,
                seed=args.seed,
                learners=args.learners,
                months=args.months,
            )
            http = httpx.AsyncClient(transport=httpx.MockTransport(sim.handler))
            client = EduExportClient(
                "http://simulator.invalid", "demo", _DEMO_SECRET, http=http, allow_insecure=True
            )
            results = await sync_source(deps, client, uuid.UUID(args.source))
            await client.aclose()
        summary = [
            {"dataset": r.dataset, "batches": r.batches, "records": r.records, "error": r.error}
            for r in results
        ]
        print(json.dumps(summary, indent=2))
        return 0 if not any(r.error for r in results) else 1
    finally:
        await deps.clickhouse.close()
        await db.dispose()


def _backup_ready(settings: Any) -> Any:
    """Check against the backup registry: verified (local or archived) and restore-tested."""
    from eduintel.backup.registry import Registry  # noqa: PLC0415

    def check(backup_id: str) -> str | None:
        registry_path = backup_service.paths(settings).registry
        if not registry_path.exists():
            return "backup registry not found here; run this command in the backup container"
        entry = Registry(registry_path).get(backup_id)
        if entry is None:
            return "unknown backup id"
        if entry.get("status") not in backup_service.VERIFIED:
            return f"status is {entry.get('status')}"
        if not entry.get("restore_tested_at"):
            return "no successful restore drill (run: eduintel backup restore <id> --mode scratch)"
        return None

    return check


async def _purge(args: argparse.Namespace, settings: Any, deps: Any) -> int:
    """``sync purge``: dry run by default; ``--execute`` removes one source's imported data."""
    from eduintel.modules.audit.service import ActorType, AuditContext  # noqa: PLC0415
    from eduintel.modules.sync.engine import SyncError  # noqa: PLC0415
    from eduintel.modules.sync.purge import execute_purge, plan_purge  # noqa: PLC0415

    try:
        source_id = uuid.UUID(args.source)
        if not args.execute:
            print(json.dumps({"dry_run": True, **await plan_purge(deps, source_id)}, indent=2))
            return 0
        if not (args.confirm_source and args.backup_id and args.reason):
            print("--execute needs --confirm-source, --backup-id and --reason", file=sys.stderr)
            return 2
        result = await execute_purge(
            deps,
            source_id,
            confirm_source=uuid.UUID(args.confirm_source),
            backup_id=args.backup_id,
            reason=args.reason,
            actor=AuditContext(ActorType.SYSTEM, None, None, None),
            backup_check=_backup_ready(settings),
        )
    except (SyncError, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 3
    print(json.dumps(result, indent=2))
    return 0


async def _probe(args: argparse.Namespace, settings: Any, db: Database) -> int:
    """``sync probe``: manifest + one small page per dataset, validated in memory; no writes
    (a real source gets one audit entry with counts only)."""
    import httpx  # noqa: PLC0415

    from eduintel.modules.audit.service import Outcome, record  # noqa: PLC0415
    from eduintel.modules.sync.client import EduExportClient  # noqa: PLC0415
    from eduintel.modules.sync.engine import SYSTEM, SyncError  # noqa: PLC0415
    from eduintel.modules.sync.probe import probe_source  # noqa: PLC0415
    from eduintel.modules.sync.runner import client_from  # noqa: PLC0415
    from eduintel.modules.sync.simulator import EduExportSimulator  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="ei-probe-") as tmp:
        if args.simulator:
            if not args.source:
                print("--simulator needs --source <synthetic source id>", file=sys.stderr)
                return 2
            try:
                source_id = uuid.UUID(args.source)
            except ValueError:
                print("--source must be a data source id (UUID)", file=sys.stderr)
                return 2
            sim = EduExportSimulator(Path(tmp), key_id="demo", secret=_DEMO_SECRET)
            client = EduExportClient(
                "http://simulator.invalid",
                "demo",
                _DEMO_SECRET,
                http=httpx.AsyncClient(transport=httpx.MockTransport(sim.handler)),
                allow_insecure=True,
            )
        else:
            if args.source:
                print(
                    "--source is only for --simulator; the configured source is probed",
                    file=sys.stderr,
                )
                return 2
            try:
                client = client_from(settings)
                source_id = uuid.UUID(settings.eduexport_source_id or "")
            except (SyncError, ValueError) as exc:
                print(f"refused: {exc}", file=sys.stderr)
                return 3
        try:
            report = await probe_source(
                settings, db.sessionmaker, client, source_id, limit=args.limit
            )
        except SyncError as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 3
        finally:
            await client.aclose()
    if not report["source"]["is_synthetic"]:
        async with db.sessionmaker() as session:
            record(
                session,
                SYSTEM,
                action="sync.probe",
                outcome=Outcome.FAILURE if report["problems"] else Outcome.SUCCESS,
                resource_type="data_source",
                resource_id=source_id,
                metadata={
                    "limit": report["limit"],
                    "received": {d: e.get("received") for d, e in report["datasets"].items()},
                    "problems": len(report["problems"]),
                },
            )
            await session.commit()
    print(json.dumps(report, indent=2, default=str))
    return 0 if not report["problems"] else 1


def _backup_command(args: argparse.Namespace) -> int:  # noqa: PLR0911
    settings = get_settings()
    if args.backup_cmd == "keygen":
        path = backup_service.keyring(settings).create(args.key_id)
        print(
            f"Created {path}. Copy this file to a password manager or offline medium NOW: "
            "without it no backup made with this key can ever be restored."
        )
        return 0
    if args.backup_cmd == "scheduler":
        asyncio.run(backup_scheduler.run_forever(settings))
        return 0
    if args.backup_cmd == "run":
        print(json.dumps(asyncio.run(backup_service.run_backup(settings, args.kind)), indent=2))
        return 0
    if args.backup_cmd == "list":
        for b in backup_service.registry(settings).recent(limit=args.limit):
            print(
                f"{b['id']}  {b['status']:<15} chunks={b['chunk_count']} "
                f"size={b['archive_size']} local={b['local_present']} "
                f"restore_tested={b['restore_tested_at'] or '-'}"
            )
        return 0
    if args.backup_cmd in ("archive", "fetch", "telegram-check"):
        return asyncio.run(_telegram_command(settings, args))
    if args.backup_cmd == "import-manifest":
        manifest = json.loads(Path(args.path).read_text())
        backup_id = archival.import_manifest(settings, backup_service.registry(settings), manifest)
        print(f"Registered {backup_id} from local chunks; run a scratch restore to test it.")
        return 0
    if args.backup_cmd == "import-index":
        index = json.loads(Path(args.path).read_text())
        backup_id = archival.import_index(backup_service.registry(settings), index)
        print(f"Registered {backup_id}; run 'eduintel backup fetch {backup_id}' to download it.")
        return 0
    if args.backup_cmd == "restore":
        backup = backup_service.registry(settings).get(args.backup_id)
        if backup and not backup["local_present"] and settings.telegram_enabled:
            asyncio.run(
                _telegram_command(
                    settings, argparse.Namespace(backup_cmd="fetch", backup_id=args.backup_id)
                )
            )
        if args.mode == "replace":
            if not args.i_understand_this_overwrites_live_data:
                print("Refusing: pass --i-understand-this-overwrites-live-data", file=sys.stderr)
                return 2
            pre = asyncio.run(backup_service.run_backup(settings, "pre-restore"))
            print(f"Pre-restore backup verified: {pre['backup_id']}")
        result = asyncio.run(backup_restore.restore(settings, args.backup_id, args.mode))
        print(json.dumps(result, indent=2))
        return 0
    print(json.dumps(backup_service.storage_report(settings), indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:  # noqa: PLR0911, PLR0915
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
    backup = sub.add_parser("backup", help="Backups: keygen, run, list, restore, archive, fetch")
    bsub = backup.add_subparsers(dest="backup_cmd", required=True)
    keygen = bsub.add_parser("keygen")
    keygen.add_argument("key_id")
    run = bsub.add_parser("run")
    run.add_argument(
        "--kind",
        choices=["daily", "weekly", "monthly", "manual", "model-release"],
        default="manual",
    )
    listing = bsub.add_parser("list")
    listing.add_argument("--limit", type=int, default=20)
    rest = bsub.add_parser("restore")
    rest.add_argument("backup_id")
    rest.add_argument("--mode", choices=["scratch", "replace"], default="scratch")
    rest.add_argument("--i-understand-this-overwrites-live-data", action="store_true")
    bsub.add_parser("storage")
    arch = bsub.add_parser("archive", help="Upload + verify a backup on Telegram ('pending' = all)")
    arch.add_argument("backup_id")
    fetch = bsub.add_parser("fetch", help="Download an archived backup from Telegram")
    fetch.add_argument("backup_id")
    imp = bsub.add_parser("import-index", help="Register a backup from its Telegram index file")
    imp.add_argument("path")
    imf = bsub.add_parser("import-manifest", help="Register local chunks from <id>.manifest.json")
    imf.add_argument("path")
    bsub.add_parser("telegram-check", help="Check bot token and channel access")
    bsub.add_parser("scheduler", help="Run overdue backups forever (backup container)")
    mdoc = sub.add_parser("metrics-doc", help="Write docs/METRIC_REGISTRY.md from the registry")
    mdoc.add_argument("--out", default="docs/METRIC_REGISTRY.md")
    sync = sub.add_parser("sync", help="Pull sync: run (configured source) | demo (simulator)")
    ssub = sync.add_subparsers(dest="sync_cmd", required=True)
    srun = ssub.add_parser("run", help="Pull the configured source (same gate as the scheduler)")
    srun.add_argument(
        "--max-batches",
        type=int,
        help="stop after N committed batches per dataset (bounded pilot; next run continues)",
    )
    srun.add_argument("--batch-records", type=int, help="records per batch for this run (min 100)")
    purge = ssub.add_parser(
        "purge",
        help="Remove one source's imported data (dry run unless --execute; audited)",
    )
    purge.add_argument("--source", required=True, help="data source id")
    purge.add_argument("--execute", action="store_true", help="actually delete (default: dry run)")
    purge.add_argument("--confirm-source", help="the same id again (required with --execute)")
    purge.add_argument("--backup-id", help="verified, restore-tested backup taken before")
    purge.add_argument("--reason", help="why (written to the audit log)")
    reset = ssub.add_parser(
        "reset", help="Forget a source's cursors: next run re-snapshots (after a source restore)"
    )
    reset.add_argument("--source", required=True, help="data source id")
    reset.add_argument("--confirm-source", required=True, help="the same id again")
    reset.add_argument("--reason", required=True, help="why (written to the audit log)")
    probe = ssub.add_parser(
        "probe",
        help="Read-only first contact: manifest + one small page per dataset, validated in "
        "memory, nothing imported",
    )
    probe.add_argument("--limit", type=int, default=100, help="records per dataset (max 500)")
    probe.add_argument("--simulator", action="store_true", help="probe the built-in simulator")
    probe.add_argument("--source", help="synthetic source id (only with --simulator)")
    demo = ssub.add_parser("demo", help="Pull a SYNTHETIC source from the built-in simulator")
    demo.add_argument("--source", required=True, help="id of a synthetic data source")
    demo.add_argument("--seed", type=int, default=7)
    demo.add_argument("--learners", type=int, default=120)
    demo.add_argument("--months", type=int, default=3)
    args = parser.parse_args(argv)

    if args.command == "metrics-doc":  # needs no settings or database
        from eduintel.modules.semantic import registry as metric_registry  # noqa: PLC0415

        Path(args.out).write_text(metric_registry.markdown(), encoding="utf-8")
        print(f"Wrote {args.out}")
        return 0
    if args.command == "generate-synthetic":  # needs no settings or database
        return _generate_synthetic(args.out, args.seed, args.learners, args.months)

    if args.command in ("backup-artifacts", "restore-artifacts"):
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING)  # stdout carries the tar
    else:
        configure_logging(get_settings().log_level)
    if args.command == "backup":
        return _backup_command(args)
    if args.command == "sync":
        return asyncio.run(_sync_command(args))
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
