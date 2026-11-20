"""Source purge: dry run reads only; execute removes exactly one source's data, keeps the
other source of the same organization intact, keeps the audit trail, and requires the
id twice, a reason and a usable backup. Synthetic only."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select

from eduintel.modules.audit.models import AuditLog
from eduintel.modules.audit.service import ActorType, AuditContext
from eduintel.modules.datasets.models import Dataset, DatasetVersion, PrivacyStatus
from eduintel.modules.ingestion.models import ImportJob
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.engine import SyncError, sync_source
from eduintel.modules.sync.models import SyncState
from eduintel.modules.sync.purge import execute_purge, plan_purge
from eduintel.modules.sync.simulator import EduExportSimulator

from .test_data_platform import (  # noqa: F401  (fixtures)
    ATTEMPTS_YAML,
    RESPONSES_YAML,
    Platform,
    _contract,
    _source,
    ch,
    deps,
    platform,
)
from .test_sync import KEY, SECRET, _client

ACTOR = AuditContext(ActorType.SYSTEM, None, None, None)
TABLES = (
    "ei_bronze.assessment_attempts",
    "ei_bronze.question_responses",
    "ei_silver.assessment_attempts",
    "ei_silver.question_responses",
)


def _ok(_: str) -> str | None:
    return None


async def _rows(deps: PipelineDeps, source: uuid.UUID) -> dict[str, int]:
    out = {}
    for table in TABLES:
        result = await deps.clickhouse.query(
            f"SELECT count() FROM {table} WHERE source_id = {{s:UUID}}",
            parameters={"s": source},
        )
        out[table] = int(result.result_rows[0][0])
    return out


async def _two_sources(platform: Platform, deps: PipelineDeps, tmp_path: Path) -> uuid.UUID:
    other = uuid.UUID(await _source(platform.admin, platform.org))
    for document in (ATTEMPTS_YAML, RESPONSES_YAML):
        contract = await _contract(platform.admin, str(other), document)
        assert (
            await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        ).status_code == 200
    for source, seed in ((platform.source, 1), (other, 2)):
        sim = EduExportSimulator(
            tmp_path / str(seed), key_id=KEY, secret=SECRET, seed=seed, learners=40, months=1
        )
        results = await sync_source(deps, _client(sim), source)
        assert all(r.error is None for r in results), results
    return other


async def _approve_current_gold(platform: Platform, deps: PipelineDeps) -> None:
    async with deps.sessionmaker() as session:
        version_id = await session.scalar(
            select(DatasetVersion.id)
            .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
            .where(
                Dataset.organization_id == platform.org,
                Dataset.layer == "gold",
                DatasetVersion.is_current.is_(True),
            )
        )
    approved = await platform.admin.post(f"/api/v1/datasets/versions/{version_id}/approve")
    assert approved.status_code == 200, approved.text


async def test_purge_removes_one_source_and_keeps_the_other(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    other = await _two_sources(platform, deps, tmp_path)
    await _approve_current_gold(platform, deps)
    target_before, other_before = await _rows(deps, platform.source), await _rows(deps, other)
    assert all(target_before.values()) and all(other_before.values())

    plan = await plan_purge(deps, platform.source)  # dry run: reads only
    assert plan["warehouse_rows"] == {f"{t}": n for t, n in target_before.items()}
    assert plan["blocked"] == [] and plan["sync_states"] > 0
    assert await _rows(deps, platform.source) == target_before

    result = await execute_purge(
        deps,
        platform.source,
        confirm_source=platform.source,
        backup_id="20261120T000000Z-manual",
        reason="first real import rolled back (test)",
        actor=ACTOR,
        backup_check=_ok,
    )
    assert all(n == 0 for n in (await _rows(deps, platform.source)).values())
    assert await _rows(deps, other) == other_before  # the other source is untouched
    assert result["gold_versions_marked_stale"] >= 1 and result["raw_files_deleted"] > 0

    async with deps.sessionmaker() as session:
        states = (await session.scalars(select(SyncState.source_id))).all()
        assert platform.source not in states and other in states
        jobs = (
            await session.scalars(select(ImportJob).where(ImportJob.source_id == platform.source))
        ).all()
        assert jobs and all(j.file_deleted_at is not None for j in jobs)  # audit trail kept
        audit = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "sync.purge", AuditLog.resource_id == str(platform.source)
            )
        )
        assert audit is not None
        statuses = (
            await session.scalars(
                select(DatasetVersion.privacy_status)
                .join(Dataset, Dataset.id == DatasetVersion.dataset_id)
                .where(Dataset.organization_id == platform.org, Dataset.layer == "gold")
            )
        ).all()
        assert (
            PrivacyStatus.APPROVED.value not in statuses
        )  # nothing built on purged data stays live
    gold_rows = await deps.clickhouse.query(
        "SELECT count() FROM ei_gold.performance_cells WHERE organization_id = {o:UUID} "
        "AND dataset_version = {v:UInt32}",
        parameters={"o": platform.org, "v": result["new_gold_version"]},
    )
    assert int(gold_rows.result_rows[0][0]) > 0  # rebuilt from the remaining source


@pytest.mark.parametrize(
    ("confirm", "reason", "backup_problem", "message"),
    [
        ("other", "a sufficiently long reason", None, "repeat the source id"),
        ("same", "short", None, "reason"),
        ("same", "a sufficiently long reason", "no successful restore drill", "not usable"),
    ],
)
async def test_purge_refuses_without_confirmation_reason_or_backup(
    platform: Platform,
    deps: PipelineDeps,
    tmp_path: Path,
    confirm: str,
    reason: str,
    backup_problem: str | None,
    message: str,
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=20, months=1)
    assert all(r.error is None for r in await sync_source(deps, _client(sim), platform.source))
    before = await _rows(deps, platform.source)
    with pytest.raises(SyncError, match=message):
        await execute_purge(
            deps,
            platform.source,
            confirm_source=platform.source if confirm == "same" else uuid.uuid4(),
            backup_id="b1",
            reason=reason,
            actor=ACTOR,
            backup_check=lambda _: backup_problem,
        )
    assert await _rows(deps, platform.source) == before
