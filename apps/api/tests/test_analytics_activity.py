"""Active learners (distinct, k-suppressed) and data status. Synthetic simulator data only."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from eduintel.modules.datasets.models import Dataset, DatasetVersion
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.engine import sync_source
from eduintel.modules.sync.simulator import EduExportSimulator

from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    ch,
    deps,
    platform,
)
from .test_sync import KEY, SECRET, _client


async def _import(platform: Platform, deps: PipelineDeps, tmp_path: Path) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=60, months=2)
    assert all(r.error is None for r in await sync_source(deps, _client(sim), platform.source))


async def _approve_gold(platform: Platform, deps: PipelineDeps) -> None:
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


async def test_data_status_before_and_after_publication(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    params = {"organization_id": str(platform.org), "synthetic": "true"}
    empty = (await platform.admin.get("/api/v1/analytics/data-status", params=params)).json()
    assert empty["published_version"] is None and empty["accepted_rows"] == 0

    await _import(platform, deps, tmp_path)
    pending = (await platform.admin.get("/api/v1/analytics/data-status", params=params)).json()
    assert pending["published_version"] is None  # imported, not yet approved
    assert pending["accepted_rows"] > 0 and pending["rejected_rows"] == 0
    source = pending["sources"][0]
    assert source["last_successful_sync_at"] and source["import_jobs"] >= 2

    await _approve_gold(platform, deps)
    status = (await platform.admin.get("/api/v1/analytics/data-status", params=params)).json()
    assert status["published_version"] is not None and status["gold_built_at"]
    assert {"performance_cells", "activity_cells"} <= set(status["gold_cells"])
    for counts in status["gold_cells"].values():
        assert 0 <= counts["suppressed"] <= counts["cells"]
    assert "learner_pseudonym" not in str(status)


async def test_active_learners_are_distinct_and_unavailable_is_not_zero(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    params = {"organization_id": str(platform.org), "synthetic": "true"}
    before = (await platform.admin.get("/api/v1/analytics/activity", params=params)).json()
    assert before["dataset_version"] is None and before["data"] is None  # nothing approved

    await _import(platform, deps, tmp_path)
    await _approve_gold(platform, deps)
    body = (await platform.admin.get("/api/v1/analytics/activity", params=params)).json()
    assert body["available"] is True
    result = await deps.clickhouse.query(
        "SELECT uniqExact(learner_pseudonym), count() FROM ei_silver.assessment_attempts FINAL "
        "WHERE organization_id = {o:UUID} AND is_synthetic",
        parameters={"o": platform.org},
    )
    learners, attempts = result.result_rows[0]
    assert body["total"] == {"suppressed": False, "learners": learners, "attempts": attempts}
    assert body["months"] and all(m["period"].endswith("-01") for m in body["months"])
    visible = [m for m in body["months"] if not m["suppressed"]]
    assert all(m["learners"] <= learners for m in visible)
    assert all(m["learners"] is None for m in body["months"] if m["suppressed"])
