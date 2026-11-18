"""Telegram archival against a fake Bot API: upload, verify, resume, fetch, index, bot."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from eduintel.backup import archival, archive, external, status
from eduintel.backup.bot import Bot, Notifier
from eduintel.backup.registry import BackupStatus, Registry
from eduintel.backup.service import paths
from eduintel.backup.telegram import TelegramClient, TelegramError
from eduintel.core.config import Environment, Settings

TOKEN = "123456:SECRET-token-value"
CHAT = "-1001234567890"
ADMIN = 4242


class FakeTelegram:
    """In-memory Bot API: documents, getFile, file download, messages, updates."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.messages: list[dict[str, Any]] = []
        self.next_id = 100
        self.fail_uploads_after: int | None = None
        self.corrupt_next_download = False
        self.updates: list[dict[str, Any]] = []
        self.requested_urls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:  # noqa: PLR0911
        self.requested_urls.append(str(request.url))
        path = request.url.path
        if path.startswith(f"/file/bot{TOKEN}/"):
            data = self.files[path.rsplit("/", 1)[1]]
            if self.corrupt_next_download:
                self.corrupt_next_download = False
                data = b"x" + data[1:]
            return httpx.Response(200, content=data)
        method = path.rsplit("/", 1)[1]
        if method == "sendDocument":
            uploads = sum(1 for m in self.messages if "document" in m)
            if self.fail_uploads_after is not None and uploads >= self.fail_uploads_after:
                return httpx.Response(500, json={"ok": False, "description": "boom"})
            body = request.read()
            marker = b"application/octet-stream\r\n\r\n"
            content = body[body.index(marker) + len(marker) : body.rindex(b"\r\n--")]
            self.next_id += 1
            file_id = f"f{self.next_id}"
            self.files[file_id] = content
            message = {"message_id": self.next_id, "document": {"file_id": file_id}}
            self.messages.append(message)
            return httpx.Response(200, json={"ok": True, "result": message})
        payload = json.loads(request.content or b"{}")
        if method == "getFile":
            fid = payload["file_id"]
            size = len(self.files[fid])
            return httpx.Response(
                200, json={"ok": True, "result": {"file_path": fid, "file_size": size}}
            )
        if method == "sendMessage":
            self.messages.append({"text": payload["text"], "chat_id": payload["chat_id"]})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        if method == "getUpdates":
            updates, self.updates = self.updates, []
            return httpx.Response(200, json={"ok": True, "result": updates})
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: unknown"})


@pytest.fixture
def fake() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def client(fake: FakeTelegram) -> TelegramClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    return TelegramClient(TOKEN, http=http, max_retries=2, backoff=0)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        environment=Environment.TEST,
        database_url=SecretStr("postgresql+asyncpg://x:y@localhost/z"),
        jwt_secret=SecretStr("x" * 40),
        backup_root=str(tmp_path / "backups"),
        backup_local_keep=5,
        EI_TELEGRAM_BOT_TOKEN=SecretStr(TOKEN),
        EI_TELEGRAM_CHAT_ID=CHAT,
        telegram_admin_ids=str(ADMIN),
    )


def _make_backup(settings: Settings, backup_id: str, size: int = 25_000) -> Registry:
    p = paths(settings)
    reg = Registry(p.registry)
    reg.create(backup_id, kind="daily", app_version="test", key_id="k1")
    directory = p.archive_dir(backup_id)
    directory.mkdir(parents=True)
    source = directory / "whole"
    source.write_bytes(os.urandom(size))
    chunks = archive.split(source, directory, backup_id, 10_000)
    sha = archive.sha256_file(source)
    source.unlink()
    manifest = {
        "backup_id": backup_id,
        "kind": "daily",
        "created_at": "2026-11-17T10:00:00+00:00",
        "app_version": "test",
        "encryption": {"key_id": "k1"},
        "archive_size": size,
        "archive_sha256": sha,
        "plain_size": size,
        "chunk_size": 10_000,
        "chunk_count": len(chunks),
    }
    reg.set_chunks(backup_id, chunks)
    reg.update(
        backup_id,
        status=BackupStatus.LOCAL_VERIFIED.value,
        archive_size=size,
        archive_sha256=sha,
        chunk_count=len(chunks),
        chunk_size=10_000,
        manifest=manifest,
        local_present=1,
    )
    return reg


async def test_archive_verifies_every_chunk_and_hides_token(
    settings: Settings, client: TelegramClient, fake: FakeTelegram
) -> None:
    reg = _make_backup(settings, "b1")
    result = await archival.archive_backup(settings, client, reg, "b1")
    assert result["status"] == "archived" and result["uploaded"] == 3
    assert reg.get("b1")["status"] == BackupStatus.ARCHIVED.value  # type: ignore[index]
    assert all(c.verified_at and c.telegram_message_id for c in reg.chunks("b1"))
    captions_have_no_token = all(TOKEN not in json.dumps(m) for m in fake.messages)
    assert captions_have_no_token
    index_name = next(f for f in fake.files.values() if b'"eduintel-telegram-index/1"' in f)
    assert b"telegram_file_id" in index_name
    assert reg.copies("b1")[0]["destination"] == "telegram"
    # Running again uploads nothing.
    again = await archival.archive_backup(settings, client, reg, "b1")
    assert again["uploaded"] == 0


async def test_interrupted_upload_resumes_and_never_marks_partial_complete(
    settings: Settings, client: TelegramClient, fake: FakeTelegram
) -> None:
    reg = _make_backup(settings, "b2")
    fake.fail_uploads_after = 1
    with pytest.raises(TelegramError) as info:
        await archival.archive_backup(settings, client, reg, "b2")
    assert TOKEN not in str(info.value)
    assert reg.get("b2")["status"] == BackupStatus.LOCAL_VERIFIED.value  # type: ignore[index]
    assert sum(1 for c in reg.chunks("b2") if c.verified_at) == 1
    fake.fail_uploads_after = None
    result = await archival.archive_backup(settings, client, reg, "b2")
    assert result["uploaded"] == 2  # only the missing chunks
    assert reg.get("b2")["status"] == BackupStatus.ARCHIVED.value  # type: ignore[index]


async def test_corrupt_remote_copy_is_rejected(
    settings: Settings, client: TelegramClient, fake: FakeTelegram
) -> None:
    reg = _make_backup(settings, "b3")
    fake.corrupt_next_download = True
    with pytest.raises(archival.ArchivalError, match="failed verification"):
        await archival.archive_backup(settings, client, reg, "b3")
    assert reg.chunks("b3")[0].telegram_file_id is None  # forgotten, will be re-uploaded
    assert reg.get("b3")["status"] == BackupStatus.LOCAL_VERIFIED.value  # type: ignore[index]


async def test_fetch_and_registry_rebuild_from_index(
    settings: Settings, client: TelegramClient, fake: FakeTelegram, tmp_path: Path
) -> None:
    reg = _make_backup(settings, "b4")
    await archival.archive_backup(settings, client, reg, "b4")
    originals = {
        c.idx: (paths(settings).archive_dir("b4") / archive.chunk_name("b4", c.idx)).read_bytes()
        for c in reg.chunks("b4")
    }
    # Disaster: local chunks and registry are gone; only Telegram remains.
    for path in paths(settings).archive_dir("b4").iterdir():
        path.unlink()
    index = json.loads(next(f for f in fake.files.values() if b"eduintel-telegram-index" in f))
    fresh = Registry(tmp_path / "new-registry.db")
    assert archival.import_index(fresh, index) == "b4"
    result = await archival.fetch_backup(settings, client, fresh, "b4")
    assert result["downloaded"] == 3
    for idx, data in originals.items():
        path = paths(settings).archive_dir("b4") / archive.chunk_name("b4", idx)
        assert path.read_bytes() == data


def test_retention_keeps_newest_per_bucket() -> None:
    backups = [
        {"id": f"d{d:02d}", "status": "archived", "created_at": f"2026-10-{d:02d}T03:00:00+00:00"}
        for d in range(1, 31)
    ] + [{"id": "failed", "status": "failed", "created_at": "2026-10-31T03:00:00+00:00"}]
    plan = archival.retention_plan(backups, daily=7, weekly=4, monthly=12)
    assert {f"d{d}" for d in range(24, 31)} <= set(plan.keep)
    assert "failed" not in plan.keep and "failed" not in plan.expired
    assert "d01" in plan.expired  # October is held by its newest backup (d30)
    assert 7 < len(plan.keep) <= 7 + 4
    assert len(plan.keep) + len(plan.expired) == 30
    assert archival.retention_plan([], daily=1, weekly=1, monthly=1).keep == []


async def test_bot_commands_are_admin_only_and_restore_needs_confirmation(
    settings: Settings, client: TelegramClient, fake: FakeTelegram
) -> None:
    _make_backup(settings, "b5")
    calls: list[str] = []

    async def backup_and_archive(kind: str) -> dict[str, Any]:
        calls.append(kind)
        return {"backup_id": "new", "chunks": 1}

    bot = Bot(settings, client, Notifier(settings, client), asyncio.Lock(), backup_and_archive)

    def msg(text: str, user: int = ADMIN, chat_type: str = "private") -> dict[str, Any]:
        return {"text": text, "from": {"id": user}, "chat": {"id": user, "type": chat_type}}

    assert await bot.handle(msg("/status", user=1)) is None  # not an admin
    assert await bot.handle(msg("/status", chat_type="channel")) is None
    assert "Latest verified" in (await bot.handle(msg("/status")) or "")
    assert "b5" in (await bot.handle(msg("/history")) or "")
    assert "/restore" in (await bot.handle(msg("/help")) or "")
    first = await bot.handle(msg("/restore b5")) or ""
    assert "confirm" in first and "NOT changed" in first
    assert "Unknown backup" in (await bot.handle(msg("/restore nope")) or "")
    await bot.handle(msg("/backup"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert calls == ["manual"]


# --------------------------------------------------------------------------- external disk


def _with_external(settings: Settings, tmp_path: Path, marker: bool) -> Settings:
    disk = tmp_path / "external-disk"
    disk.mkdir(exist_ok=True)
    if marker:
        (disk / external.MARKER).write_text("")
    return settings.model_copy(update={"external_backup_dir": str(disk), "external_keep": 1})


def test_external_copy_needs_marker_and_verifies(settings: Settings, tmp_path: Path) -> None:
    reg = _make_backup(settings, "e1")
    unplugged = _with_external(settings, tmp_path, marker=False)
    assert external.copy_missing(unplugged, reg) == []
    with pytest.raises(external.ExternalUnavailableError):
        external.copy_backup(unplugged, reg, "e1")

    plugged = _with_external(settings, tmp_path, marker=True)
    copied = external.copy_missing(plugged, reg)
    assert copied[0]["backup_id"] == "e1"
    target = Path(copied[0]["path"])
    assert archive.verify_chunks(target, "e1", reg.chunks("e1")) == []
    assert reg.copies("e1")[0]["destination"] == "external"
    assert external.copy_missing(plugged, reg) == []  # already copied


def test_external_retention_never_drops_the_only_copy(settings: Settings, tmp_path: Path) -> None:
    plugged = _with_external(settings, tmp_path, marker=True)
    reg = _make_backup(settings, "e2")
    _make_backup(settings, "e3")
    external.copy_backup(plugged, reg, "e2")
    external.copy_backup(plugged, reg, "e3")
    # e2 exists nowhere else: keep it although it is beyond external_keep=1.
    reg.update("e2", local_present=0)
    reg.update("e3", local_present=0)
    assert external.apply_retention(plugged, reg) == []
    # Once it is archived on Telegram, the external copy beyond the target may go.
    reg.update("e2", status=BackupStatus.ARCHIVED.value)
    assert external.apply_retention(plugged, reg) == ["e2"]  # e3 is newer (or same second, id)
    assert not any(c["destination"] == "external" for c in reg.copies("e2"))
    assert any(c["destination"] == "external" for c in reg.copies("e3"))


def test_status_snapshot_has_no_secrets(settings: Settings) -> None:
    reg = _make_backup(settings, "s1")
    status.write(settings, reg, {"backup_id": "s1", "seconds": 1.0})
    path = paths(settings).root / "status" / "status.json"
    data = json.loads(path.read_text())
    assert data["history"][0]["id"] == "s1"
    assert data["telegram"]["enabled"] is True
    assert data["external"]["configured"] is False
    assert TOKEN not in path.read_text()


def test_import_manifest_from_external_copy(settings: Settings, tmp_path: Path) -> None:
    reg = _make_backup(settings, "m1")
    manifest = {
        **reg.get("m1")["manifest"],  # type: ignore[index]
        "format": "eduintel-backup/2",
        "chunks": [{"idx": c.idx, "size": c.size, "sha256": c.sha256} for c in reg.chunks("m1")],
    }
    fresh = Registry(tmp_path / "rebuilt.db")
    assert archival.import_manifest(settings, fresh, manifest) == "m1"
    assert fresh.get("m1")["status"] == BackupStatus.LOCAL_VERIFIED.value  # type: ignore[index]
    (paths(settings).archive_dir("m1") / archive.chunk_name("m1", 0)).write_bytes(b"x")
    with pytest.raises(archival.ArchivalError, match="corrupt"):
        archival.import_manifest(settings, Registry(tmp_path / "other.db"), manifest)
