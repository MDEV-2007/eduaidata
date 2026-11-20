"""``sync probe``: read-only first contact. Validates one small page per dataset in memory and
writes nothing; refuses a real source without approval before any request. Synthetic only."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from eduintel.modules.audit.models import AuditLog
from eduintel.modules.ingestion.models import ImportJob
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.engine import SyncError
from eduintel.modules.sync.models import SyncState
from eduintel.modules.sync.probe import probe_source
from eduintel.modules.sync.simulator import EduExportSimulator

from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    _source,
    ch,
    deps,
    platform,
)
from .test_sync import KEY, SECRET, _client


async def _footprint(deps: PipelineDeps, source: uuid.UUID) -> tuple[int, int, int, int]:
    async with deps.sessionmaker() as session:
        jobs = await session.scalar(
            select(func.count()).select_from(ImportJob).where(ImportJob.source_id == source)
        )
        states = await session.scalar(
            select(func.count()).select_from(SyncState).where(SyncState.source_id == source)
        )
        audits = await session.scalar(select(func.count()).select_from(AuditLog))
    result = await deps.clickhouse.query(
        "SELECT count() FROM ei_bronze.assessment_attempts WHERE source_id = {s:UUID}",
        parameters={"s": source},
    )
    return int(jobs or 0), int(states or 0), int(audits or 0), int(result.result_rows[0][0])


async def test_probe_validates_in_memory_and_writes_nothing(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=30, months=1)
    before = await _footprint(deps, platform.source)
    report = await probe_source(
        deps.settings, deps.sessionmaker, _client(sim), platform.source, limit=25
    )
    assert report["problems"] == [], report["problems"]
    assert report["writes"] == "none"
    for dataset in ("assessment_attempts", "question_responses"):
        entry = report["datasets"][dataset]
        assert 0 < entry["received"] <= 25 and entry["accepted"] == entry["received"]
        assert entry["unknown_fields"] == [] and entry["pii_hits"] == {}
    assert await _footprint(deps, platform.source) == before  # no job, cursor, row or audit
    assert sim.requests == 4  # manifest + labels + two record pages


async def test_probe_reports_fields_and_pii_outside_the_contract(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=10, months=1)
    rows: list[dict[str, Any]] = sim.data["assessment_attempts"]
    rows[0]["phone_number"] = "+998000000000"  # a field the contract does not declare
    rows[1]["assessment_key"] = "leak@example.com"  # PII inside a declared string field
    report = await probe_source(
        deps.settings, deps.sessionmaker, _client(sim), platform.source, limit=50
    )
    entry = report["datasets"]["assessment_attempts"]
    assert entry["unknown_fields"] == ["phone_number"] and entry["unknown_field_count"] == 1
    assert "phone_number" not in entry["null_share"]  # only contract fields are profiled
    assert any(k.startswith("assessment_key:") for k in entry["pii_hits"])
    assert any("outside the contract" in p for p in report["problems"])
    # Counts only: the report never contains a record value.
    assert "leak@example.com" not in str(report) and "+998000000000" not in str(report)


async def test_probe_refuses_a_real_source_before_any_request(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    real = uuid.UUID(await _source(platform.admin, platform.org, source_type="platform"))
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=5, months=1)
    assert deps.settings.eduexport_real_data_approved is False
    with pytest.raises(SyncError, match="refusing to probe real learner data"):
        await probe_source(deps.settings, deps.sessionmaker, _client(sim), real)
    assert sim.requests == 0


async def test_probe_reports_an_incompatible_manifest(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=5, months=1)
    sim.manifest_override = {"contract_version": "2.0.0"}
    report = await probe_source(deps.settings, deps.sessionmaker, _client(sim), platform.source)
    assert report["datasets"] == {} and report["problems"][0].startswith("manifest:")
    assert sim.requests == 1
