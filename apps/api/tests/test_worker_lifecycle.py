"""Worker resource lifecycle: every client opened at startup is closed at shutdown, also
when a step fails, and when startup itself fails (arq skips on_shutdown then)."""

from __future__ import annotations

import importlib
from typing import Any, ClassVar

import pytest
from pydantic import SecretStr

from eduintel.core import config

# Never connects: every resource below is a fake. Built here because the worker module
# reads its settings at import time.
_SETTINGS = config.Settings(
    environment=config.Environment.TEST,
    database_url=SecretStr("postgresql+asyncpg://unused@127.0.0.1:9/unused"),
    jwt_secret=SecretStr("test-secret-" + "x" * 40),
    metrics_enabled=False,
)


def _import_worker() -> Any:
    original = config.get_settings
    config.get_settings = lambda: _SETTINGS  # type: ignore[assignment]
    try:
        return importlib.import_module("eduintel.worker")
    finally:
        config.get_settings = original  # type: ignore[assignment]


worker = _import_worker()


class _Closable:
    def __init__(self, fail: bool = False) -> None:
        self.closed = 0
        self.fail = fail

    async def close(self) -> None:
        self.closed += 1
        if self.fail:
            raise RuntimeError("close failed")


class _FakeDb:
    instances: ClassVar[list[_FakeDb]] = []

    def __init__(self, url: str) -> None:
        self.sessionmaker = object()
        self.disposed = 0
        _FakeDb.instances.append(self)

    async def dispose(self) -> None:
        self.disposed += 1


async def _noop(*args: Any, **kwargs: Any) -> int:
    return 0


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    made: dict[str, Any] = {"clickhouse": _Closable(), "queue": _Closable()}
    _FakeDb.instances.clear()

    async def fake_client(settings: Any) -> _Closable:
        return made["clickhouse"]

    monkeypatch.setattr(worker, "_settings", _SETTINGS)
    monkeypatch.setattr(worker, "Database", _FakeDb)
    monkeypatch.setattr(worker, "ArqJobQueue", lambda url: made["queue"])
    monkeypatch.setattr(worker, "build_object_store", lambda settings: object())
    monkeypatch.setattr(worker, "get_async_client", fake_client)
    monkeypatch.setattr(worker, "configure_logging", lambda level: None)
    monkeypatch.setattr(worker, "init_sentry", lambda *a: None)
    monkeypatch.setattr(worker, "worker_heartbeat", _noop)
    for name in ("recover_stale_runs", "record_event", "interrupt_worker_runs", "worker_stopped"):
        monkeypatch.setattr(worker.jobs, name, _noop)
    return made


async def test_shutdown_closes_clickhouse_queue_and_db(fakes: dict[str, Any]) -> None:
    ctx: dict[str, Any] = {}
    await worker.startup(ctx)
    assert ctx["deps"].clickhouse is fakes["clickhouse"]
    await worker.shutdown(ctx)
    assert fakes["clickhouse"].closed == 1
    assert fakes["queue"].closed == 1
    assert _FakeDb.instances[0].disposed == 1
    assert "heartbeat_task" not in ctx


async def test_failing_close_does_not_skip_the_rest(fakes: dict[str, Any]) -> None:
    fakes["clickhouse"].fail = True
    ctx: dict[str, Any] = {}
    await worker.startup(ctx)
    await worker.shutdown(ctx)  # must not raise
    assert fakes["clickhouse"].closed == 1
    assert fakes["queue"].closed == 1
    assert _FakeDb.instances[0].disposed == 1


async def test_failing_bookkeeping_still_closes(
    fakes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("db down")

    ctx: dict[str, Any] = {}
    await worker.startup(ctx)
    monkeypatch.setattr(worker.jobs, "interrupt_worker_runs", boom)
    await worker.shutdown(ctx)
    assert fakes["clickhouse"].closed == 1 and _FakeDb.instances[0].disposed == 1


async def test_startup_failure_releases_opened_resources(
    fakes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*args: Any, **kwargs: Any) -> int:
        raise RuntimeError("recovery failed")

    monkeypatch.setattr(worker.jobs, "recover_stale_runs", boom)
    ctx: dict[str, Any] = {}
    with pytest.raises(RuntimeError, match="recovery failed"):
        await worker.startup(ctx)
    assert fakes["clickhouse"].closed == 1
    assert fakes["queue"].closed == 1
    assert _FakeDb.instances[0].disposed == 1
    assert "heartbeat_task" not in ctx  # heartbeat loop cancelled


async def test_shutdown_after_partial_startup_does_not_raise(fakes: dict[str, Any]) -> None:
    ctx: dict[str, Any] = {"queue": fakes["queue"]}  # startup failed before db/deps
    await worker.shutdown(ctx)
    assert fakes["queue"].closed == 1
