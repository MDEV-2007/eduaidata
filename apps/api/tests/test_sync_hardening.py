"""Export client retries, error classes, the per-request approval gate, the manifest check and
batch deduplication. Synthetic simulator only; no network."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from eduintel.core.config import Settings
from eduintel.modules.ingestion.models import ImportJob
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.client import EduExportClient, EduExportError
from eduintel.modules.sync.engine import SyncError, sync_source
from eduintel.modules.sync.models import SyncState
from eduintel.modules.sync.simulator import EduExportSimulator

from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    ch,
    deps,
    platform,
)
from .test_sync import KEY, SECRET, _client


def _recording_client(
    sim: EduExportSimulator, sleeps: list[float], max_attempts: int = 4
) -> EduExportClient:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    http = httpx.AsyncClient(transport=httpx.MockTransport(sim.handler))
    return EduExportClient(
        "http://sim.invalid",
        KEY,
        SECRET,
        http=http,
        allow_insecure=True,
        sleep=sleep,
        max_attempts=max_attempts,
    )


async def test_transient_errors_are_retried_with_backoff(tmp_path: Path) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=5, months=1)
    sleeps: list[float] = []
    sim.fail_next = 2
    page = await _recording_client(sim, sleeps).page("labels")
    assert page.records and sleeps == [2.0, 4.0] and sim.requests == 3

    sim.fail_next = 9
    with pytest.raises(EduExportError) as err:
        await _recording_client(sim, sleeps := [], max_attempts=3).page("labels")
    assert err.value.code == "server_error" and len(sleeps) == 2


async def test_rate_limit_honours_retry_after_and_auth_errors_fail_at_once() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"}, json={})
        return httpx.Response(401, json={"detail": "unauthorized"})

    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = EduExportClient(
        "http://x.invalid", KEY, SECRET, http=http, allow_insecure=True, sleep=sleep
    )
    with pytest.raises(EduExportError) as err:
        await client.page("labels")
    assert err.value.code == "unauthorized"
    assert sleeps == [7.0] and len(calls) == 2  # 401 is never retried


@pytest.mark.parametrize(
    ("status", "code"),
    [(400, "bad_request"), (403, "forbidden"), (404, "not_found"), (409, "cursor_ahead")],
)
async def test_errors_are_classified_and_not_retried(status: int, code: str) -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(status, json={})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = EduExportClient("http://x.invalid", KEY, SECRET, http=http, allow_insecure=True)
    with pytest.raises(EduExportError) as err:
        await client.page("labels")
    assert err.value.code == code and len(calls) == 1


async def test_guard_runs_before_every_request(tmp_path: Path) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=5, months=1)
    client = _client(sim)

    def closed() -> None:
        raise SyncError("gate closed")

    client.guard = closed
    with pytest.raises(SyncError):
        await client.page("labels")
    with pytest.raises(SyncError):
        await client.manifest()
    assert sim.requests == 0  # nothing was sent


async def test_missing_or_incompatible_manifest_imports_nothing(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=10, months=1)
    for override, expected in (
        ("missing", "not_found"),
        ({"contract_version": "2.0.0"}, "not supported"),
        ({"is_synthetic": False}, "does not match"),
        ({"datasets": {"labels": {"fields": [], "modes": ["snapshot"]}}}, "does not offer"),
    ):
        sim.manifest_override = override
        sim.requests = 0
        results = await sync_source(deps, _client(sim), platform.source)
        assert [r.dataset for r in results] == ["source"]
        assert results[0].error is not None
        assert expected in results[0].error or override == "missing"
        assert sim.requests == 1  # only the manifest was requested
    async with deps.sessionmaker() as session:
        jobs = await session.scalars(
            select(ImportJob).where(ImportJob.source_id == platform.source)
        )
        states = await session.scalars(
            select(SyncState).where(SyncState.source_id == platform.source)
        )
        assert jobs.all() == [] and all(s.cursor is None for s in states)


async def test_duplicates_in_a_batch_are_counted_and_loaded_once(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=10, months=1)
    attempts = sim.data["assessment_attempts"]
    sim.append("assessment_attempts", [dict(attempts[0]), dict(attempts[1])])
    results = {r.dataset: r for r in await sync_source(deps, _client(sim), platform.source)}
    outcome = results["assessment_attempts"]
    assert outcome.error is None
    assert outcome.received == len(attempts)  # includes the two repeats
    assert outcome.duplicates == 2
    assert outcome.records == len(attempts) - 2


def test_safety_defaults_cannot_enable_real_data(settings: Settings) -> None:
    """The approval flag defaults to off, and the test settings configure no export source."""
    assert Settings.model_fields["eduexport_real_data_approved"].default is False
    assert settings.eduexport_real_data_approved is False
    assert settings.eduexport_enabled is False and settings.eduexport_url is None


def test_conftest_refuses_remote_export_hosts_and_the_reserved_test_database() -> None:
    env = {**os.environ, "EI_EDUEXPORT_URL": "https://ilmildizi.example/api"}
    remote = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--co", "-p", "no:cacheprovider", __file__],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (
        remote.returncode != 0 and "never contact a remote source" in remote.stdout + remote.stderr
    )
    env = {**os.environ, "EI_TEST_DATABASE_NAME": "eduintel_test"}
    reserved = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--co", "-p", "no:cacheprovider", __file__],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert reserved.returncode != 0 and "not an allowed test database" in (
        reserved.stdout + reserved.stderr
    )
