"""EduAnalytics: approval gating, version pinning, suppression, scoping, export."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from eduintel.modules.analytics.metrics import (
    ScoreSums,
    approx_median,
    classify_topics,
    completion_rate,
    stddev,
)
from eduintel.modules.analytics.router import to_csv
from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.synthetic import generate

from .conftest import LoginAs, MakeUser
from .test_data_platform import (  # noqa: F401  (fixtures)
    MakeOrg,
    Platform,
    _attempt,
    _jsonl,
    _run,
    _upload,
    ch,
    deps,
    platform,
)

# --------------------------------------------------------------------------- unit


def test_metric_formulas() -> None:
    assert approx_median([0, 0, 0, 0, 0, 10, 0, 0, 0, 0]) == 55.0
    assert approx_median([0] * 10) is None
    sums = ScoreSums(
        n=3, score_sum=150, score_sq_sum=150**2 / 3 + 200, questions_total=60, unanswered_total=6
    )
    assert stddev(sums) == pytest.approx(10.0)
    assert completion_rate(sums) == pytest.approx(0.9)
    assert classify_topics({"a": 0.9, "b": 0.6, "c": 0.75}) == {
        "a": "strong",
        "b": "weak",
        "c": "typical",
    }


def test_csv_export_neutralizes_formulas() -> None:
    out = to_csv([{"subject": "=HYPERLINK(1)", "avg": 1.5, "nested": [{"x": 1}]}])
    assert out.splitlines() == ["subject,avg", "'=HYPERLINK(1),1.5"]


# --------------------------------------------------------------------------- helpers


async def _import_synthetic(p: Platform, deps: PipelineDeps, tmp: Path, **kw: Any) -> None:
    files = {f.dataset: f for f in generate(tmp, **kw)}
    for name in ("assessment_attempts", "question_responses"):
        job = await _run(
            p.admin, deps, await _upload(p.admin, p.source, name, files[name].path.read_bytes())
        )
        assert job["status"] == "completed", job
    labels = json.loads((tmp / "labels.json").read_text())
    for kind, items in labels.items():
        response = await p.admin.put(
            f"/api/v1/sources/{p.source}/labels", json={"kind": kind, "items": items}
        )
        assert response.status_code == 200, response.text


async def _gold_version(client: AsyncClient, org: uuid.UUID) -> dict[str, Any]:
    datasets = (await client.get("/api/v1/datasets", params={"organization_id": str(org)})).json()
    gold = next(d for d in datasets if d["layer"] == "gold")
    version: dict[str, Any] = gold["current_version"]
    return version


async def _approve_current(p: Platform) -> int:
    version = await _gold_version(p.admin, p.org)
    response = await p.admin.post(f"/api/v1/datasets/versions/{version['id']}/approve")
    assert response.status_code == 200, response.text
    number: int = version["version"]
    return number


def _q(p: Platform, **extra: Any) -> dict[str, Any]:
    return {"organization_id": str(p.org), "synthetic": "true", **extra}


# --------------------------------------------------------------------------- tests


async def test_analytics_served_only_from_approved_version(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    await _import_synthetic(platform, deps, tmp_path, seed=5, learners=300, months=4)
    pending = (await platform.admin.get("/api/v1/analytics/overview", params=_q(platform))).json()
    assert pending["dataset_version"] is None and pending["data"] is None

    version = await _approve_current(platform)
    body = (await platform.admin.get("/api/v1/analytics/overview", params=_q(platform))).json()
    assert body["dataset_version"] == version
    assert body["synthetic"] is True
    data = body["data"]
    assert data["attempts"] > 0
    assert 0 <= data["average_score"] <= 100
    assert data["subjects_covered"] == 3
    assert data["topics_analyzed"] == 15
    assert sum(data["score_distribution"]) == data["attempts"]
    assert data["data_quality_score"] == 100.0

    subjects = (await platform.admin.get("/api/v1/analytics/subjects", params=_q(platform))).json()
    names = {s["subject"] for s in subjects["data"]}
    assert names == {"Mathematics", "Physics", "English"}
    math_id = next(s["subject_id"] for s in subjects["data"] if s["subject"] == "Mathematics")
    detail = (
        await platform.admin.get(f"/api/v1/analytics/subjects/{math_id}", params=_q(platform))
    ).json()["data"]
    assert {t["subject"] for t in detail["topics"]} == {"Mathematics"}
    assert len(detail["hardest_questions"]) == 10

    trends = (await platform.admin.get("/api/v1/analytics/trends", params=_q(platform))).json()
    assert trends["data"]["sufficient_history"] is True
    assert len(trends["data"]["points"]) == 4
    quarterly = (
        await platform.admin.get(
            "/api/v1/analytics/trends", params=_q(platform, granularity="quarter")
        )
    ).json()
    assert quarterly["data"]["sufficient_history"] is False  # 4 months span 2 quarters

    # Filters narrow results; unsupported ones are reported, not silently dropped.
    grade = (
        await platform.admin.get("/api/v1/analytics/assessments", params=_q(platform, grade=10))
    ).json()
    assert grade["ignored_filters"] == ["grade"]


async def test_published_version_stays_while_newer_build_is_pending(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    await _import_synthetic(platform, deps, tmp_path / "a", seed=8, learners=200, months=2)
    first = await _approve_current(platform)
    before = (await platform.admin.get("/api/v1/analytics/overview", params=_q(platform))).json()

    more = [_attempt(n, attempt_key=f"extra-{n}") for n in range(40)]
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(more)),
    )
    assert job["status"] == "completed"

    during = (await platform.admin.get("/api/v1/analytics/overview", params=_q(platform))).json()
    assert during["dataset_version"] == first
    assert during["data"]["attempts"] == before["data"]["attempts"]
    assert during["data"]["newer_version_pending_review"] is True

    second = await _approve_current(platform)
    after = (await platform.admin.get("/api/v1/analytics/overview", params=_q(platform))).json()
    assert after["dataset_version"] == second > first
    assert after["data"]["attempts"] >= before["data"]["attempts"]


async def test_small_cells_never_reach_analytics(platform: Platform, deps: PipelineDeps) -> None:
    rows = [_attempt(n) for n in range(30)]  # 7 learners < k
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(rows)),
    )
    assert job["status"] == "completed"
    await _approve_current(platform)
    body = (await platform.admin.get("/api/v1/analytics/overview", params=_q(platform))).json()
    assert body["data"]["attempts"] == 0
    assert body["data"]["average_score"] is None
    assert body["suppression"] == {"cells": 1, "suppressed": 1}
    subjects = (await platform.admin.get("/api/v1/analytics/subjects", params=_q(platform))).json()
    assert subjects["data"] == []


async def test_analytics_scope_and_export_audit(
    platform: Platform,
    deps: PipelineDeps,
    make_user: MakeUser,
    login_as: LoginAs,
    make_org: MakeOrg,
    tmp_path: Path,
) -> None:
    await _import_synthetic(platform, deps, tmp_path, seed=3, learners=150, months=2)
    await _approve_current(platform)

    analyst = await login_as(await make_user((Role.DATA_ANALYST, platform.org)))
    assert (await analyst.get("/api/v1/analytics/overview", params=_q(platform))).status_code == 200
    outsider = await login_as(await make_user((Role.DATA_ANALYST, await make_org())))
    assert (
        await outsider.get("/api/v1/analytics/overview", params=_q(platform))
    ).status_code == 404

    # Real-data view of the same org has nothing published: synthetic never leaks into it.
    real = await analyst.get(
        "/api/v1/analytics/overview", params={"organization_id": str(platform.org)}
    )
    assert real.json()["dataset_version"] is None

    export = await analyst.get("/api/v1/analytics/export.csv", params=_q(platform, view="subjects"))
    assert export.status_code == 200
    lines = export.text.splitlines()
    assert lines[0] == "# SYNTHETIC DATA - not real learners"
    assert lines[1].startswith("subject_id,subject,attempts")
    assert "synthetic-subjects" in export.headers["content-disposition"]

    audit = (
        await platform.admin.get(
            "/api/v1/audit-logs", params={"organization_id": str(platform.org)}
        )
    ).json()["items"]
    assert any(e["action"] == "analytics.exported" for e in audit)


async def test_labels_reject_contact_details(platform: Platform) -> None:
    response = await platform.admin.put(
        f"/api/v1/sources/{platform.source}/labels",
        json={"kind": "subject", "items": [{"key": "math", "label": "Ask teacher@school.uz"}]},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "pii_detected"
