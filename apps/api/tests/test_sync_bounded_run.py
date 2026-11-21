"""Bounded ``sync run`` for a controlled first pilot: stops after N batches per dataset,
the next run resumes from the cursor, nothing is imported twice. Synthetic simulator only."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync import runner
from eduintel.modules.sync.engine import SyncError
from eduintel.modules.sync.simulator import EduExportSimulator

from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    ch,
    deps,
    platform,
)
from .test_sync import KEY, SECRET, _client, _states


def _configured(deps: PipelineDeps, platform: Platform) -> PipelineDeps:
    settings = deps.settings.model_copy(update={"eduexport_source_id": str(platform.source)})
    return dataclasses.replace(deps, settings=settings)


async def test_bounded_run_then_resume_imports_everything_once(
    platform: Platform, deps: PipelineDeps, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=60, months=2)
    monkeypatch.setattr(runner, "client_from", lambda settings: _client(sim))
    configured = _configured(deps, platform)
    total = len(sim.data["assessment_attempts"])
    assert total > 100

    first = await runner.run_configured(configured, max_batches=1, batch_records=100)
    assert all(r["error"] is None for r in first)
    after_first = (await _states(deps, platform.source))["assessment_attempts"].records_synced
    assert 0 < after_first <= 100 < total  # bounded: one batch of at most 100 records

    rest = await runner.run_configured(configured)
    assert all(r["error"] is None for r in rest)
    final = (await _states(deps, platform.source))["assessment_attempts"].records_synced
    assert final == total  # resumed from the cursor, nothing skipped or repeated

    result = await deps.clickhouse.query(
        "SELECT count(), uniqExact(attempt_id) FROM ei_silver.assessment_attempts FINAL "
        "WHERE organization_id = {o:UUID}",
        parameters={"o": platform.org},
    )
    rows, distinct = result.result_rows[0]
    assert rows == distinct == total


@pytest.mark.parametrize(("max_batches", "batch_records"), [(0, None), (None, 99)])
async def test_bounded_run_rejects_invalid_bounds(
    platform: Platform,
    deps: PipelineDeps,
    monkeypatch: pytest.MonkeyPatch,
    max_batches: int | None,
    batch_records: int | None,
) -> None:
    monkeypatch.setattr(runner, "client_from", lambda settings: pytest.fail("must not connect"))
    with pytest.raises(SyncError):
        await runner.run_configured(
            _configured(deps, platform), max_batches=max_batches, batch_records=batch_records
        )
