"""Semantic metric registry: completeness and binding to the analytics views."""

from __future__ import annotations

from pathlib import Path

from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.semantic import registry
from eduintel.modules.semantic.registry import Counts, Kind

from .test_analytics import _approve_current, _import_synthetic, _q
from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    ch,
    deps,
    platform,
)

REQUIRED = (
    "id",
    "name",
    "definition",
    "formula",
    "unit",
    "sources",
    "time_window",
    "population",
    "filters",
    "aggregation",
    "privacy",
    "version",
    "validation",
)


def test_every_metric_is_fully_defined() -> None:
    ids = [m.id for m in registry.METRICS]
    assert len(ids) == len(set(ids)), "metric ids must be unique"
    for metric in registry.METRICS:
        described = metric.describe()
        missing = [k for k in REQUIRED if described[k] in (None, "", [])]
        assert not missing, f"{metric.id} lacks {missing}"
        assert metric.version >= 1


def test_counts_are_not_interchangeable() -> None:
    by_unit = {m.id: m.counts for m in registry.METRICS}
    assert by_unit["attempts.total"] is Counts.ATTEMPTS
    assert by_unit["assessments.count"] is Counts.ASSESSMENTS
    assert by_unit["topic.correct_rate"] is Counts.ANSWERS
    assert by_unit["data.quality_score"] is Counts.IMPORT_RECORDS


def test_model_outputs_are_marked_as_predictions() -> None:
    assert registry.get("question.irt_difficulty").kind is Kind.PREDICTION
    assert registry.get("score.ci95").kind is Kind.ESTIMATE
    assert registry.get("score.mean").kind is Kind.MEASURED


async def test_bindings_match_views(platform: Platform, deps: PipelineDeps, tmp_path: Path) -> None:
    """Every metric's (view, field) binding exists in the live analytics response."""
    await _import_synthetic(platform, deps, tmp_path, seed=11, learners=200, months=3)
    await _approve_current(platform)
    for metric in registry.METRICS:
        response = await platform.admin.get(f"/api/v1/analytics/{metric.view}", params=_q(platform))
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        row = data[0] if isinstance(data, list) else data
        assert metric.field in row, f"{metric.id}: {metric.view} has no field {metric.field}"

    listed = (await platform.admin.get("/api/v1/semantic/metrics")).json()
    assert {m["id"] for m in listed} == {m.id for m in registry.METRICS}
    assert (await platform.admin.get("/api/v1/semantic/metrics/nope")).status_code == 404


def test_metric_registry_doc_is_current() -> None:
    doc = Path(__file__).resolve().parents[3] / "docs" / "METRIC_REGISTRY.md"
    assert doc.read_text("utf-8") == registry.markdown(), "run: eduintel metrics-doc"
