"""EduResearch: statistics from sufficient statistics, reproducibility, governed exports."""

from __future__ import annotations

import io
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest
from scipy import stats as sp

from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.research import stats

from .conftest import LoginAs, MakeUser
from .test_analytics import _approve_current, _import_synthetic
from .test_data_platform import (  # noqa: F401  (fixtures)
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


def _sums(key: str, values: np.ndarray) -> stats.GroupSums:
    return stats.GroupSums(key, len(values), float(values.sum()), float((values**2).sum()))


def test_welch_and_anova_match_scipy_on_raw_data() -> None:
    rng = np.random.default_rng(3)
    a, b, c = rng.normal(55, 12, 400), rng.normal(52, 15, 300), rng.normal(50, 10, 250)
    welch = stats.welch_t_test(_sums("a", a), _sums("b", b))
    expected = sp.ttest_ind(a, b, equal_var=False)
    assert welch["t"] == pytest.approx(expected.statistic, rel=1e-6)
    assert welch["p_value"] == pytest.approx(expected.pvalue, rel=1e-4)
    anova = stats.one_way_anova([_sums("a", a), _sums("b", b), _sums("c", c)])
    f = sp.f_oneway(a, b, c)
    assert anova["f"] == pytest.approx(f.statistic, rel=1e-6)
    assert anova["p_value"] == pytest.approx(f.pvalue, rel=1e-3, abs=1e-12)


def test_proportions_and_trend() -> None:
    z = stats.two_proportion_z_test(60, 100, 45, 100)
    assert z["difference"] == pytest.approx(0.15)
    assert z["p_value"] is not None and z["p_value"] < 0.05
    trend = stats.weighted_trend([(0, 50.0, 100), (1, 52.0, 100), (2, 54.0, 100), (3, 56.0, 100)])
    assert trend["slope_per_period"] == pytest.approx(2.0)
    with pytest.raises(ValueError):
        stats.weighted_trend([(0, 1.0, 1), (1, 2.0, 1)])


# --------------------------------------------------------------------------- integration


async def _project(client: Any, p: Platform) -> str:
    response = await client.post(
        "/api/v1/research/projects",
        json={
            "organization_id": str(p.org),
            "synthetic": True,
            "title": "Grade differences",
            "research_question": "Do grade 11 learners score higher than grade 9 learners?",
        },
    )
    assert response.status_code == 201, response.text
    project_id: str = response.json()["id"]
    return project_id


@pytest.mark.clickhouse
async def test_research_workflow_is_reproducible_and_governed(
    platform: Platform,
    deps: PipelineDeps,
    make_user: MakeUser,
    login_as: LoginAs,
    tmp_path: Path,
) -> None:
    await _import_synthetic(platform, deps, tmp_path, seed=41, learners=400, months=4)
    pinned = await _approve_current(platform)
    researcher_user = await make_user((Role.RESEARCHER, platform.org))
    researcher = await login_as(researcher_user)
    project_id = await _project(researcher, platform)

    specs = [
        (
            "Grade 9 vs 11",
            {
                "type": "group_comparison",
                "dimension": "grade_level",
                "group_a": "9",
                "group_b": "11",
            },
        ),
        ("Grades ANOVA", {"type": "anova", "dimension": "grade_level"}),
        ("Monthly trend", {"type": "trend_test"}),
        (
            "Practice vs mock correctness",
            {
                "type": "proportion_comparison",
                "dimension": "assessment_type",
                "group_a": "practice",
                "group_b": "mock",
            },
        ),
        ("Distribution", {"type": "distribution"}),
    ]
    analyses = []
    for title, spec in specs:
        response = await researcher.post(
            f"/api/v1/research/projects/{project_id}/analyses", json={"title": title, "spec": spec}
        )
        assert response.status_code == 201, response.text
        analyses.append(response.json())
    welch = analyses[0]["result"]
    assert welch["n_a"] > 0 and welch["n_b"] > 0 and welch["p_value"] is not None
    assert analyses[2]["result"]["periods"] == 4

    # A newer import creates gold v+1; pinned analyses must still reproduce on version v.
    more = [_attempt(n, attempt_key=f"later-{n}") for n in range(30)]
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(more)),
    )
    assert job["status"] == "completed"
    await _approve_current(platform)
    for analysis in analyses:
        rerun = (await researcher.post(f"/api/v1/research/analyses/{analysis['id']}/rerun")).json()
        assert rerun["reproduced"] is True, analysis["title"]
    assert pinned >= 1

    report = await researcher.get(f"/api/v1/research/projects/{project_id}/report.md")
    assert report.status_code == 200
    assert "SYNTHETIC DATA" in report.text and "Grade 9 vs 11" in report.text
    assert "Reproduced: yes" in report.text

    # Exports: requester cannot approve; another approver can; download is audited.
    export = (
        await researcher.post(
            f"/api/v1/research/projects/{project_id}/exports",
            json={
                "gold_table": "performance_cells",
                "file_format": "parquet",
                "justification": "Replication of the grade comparison in an external notebook.",
            },
        )
    ).json()
    pending = await researcher.get(f"/api/v1/research/exports/{export['id']}/download")
    assert pending.status_code == 409
    assert (
        await researcher.post(f"/api/v1/research/exports/{export['id']}/approve", json={})
    ).status_code == 404
    approved = await platform.admin.post(
        f"/api/v1/research/exports/{export['id']}/approve", json={}
    )
    assert approved.json()["status"] == "approved"
    download = await researcher.get(f"/api/v1/research/exports/{export['id']}/download")
    assert download.status_code == 200
    frame = pl.read_parquet(io.BytesIO(download.content))
    assert frame.height > 0
    assert {"learner_pseudonym", "organization_id", "suppressed"}.isdisjoint(frame.columns)
    assert frame["is_synthetic"].all()
    other = await login_as(await make_user((Role.RESEARCHER, platform.org)))
    assert (await other.get(f"/api/v1/research/exports/{export['id']}/download")).status_code == 404


@pytest.mark.clickhouse
async def test_research_scope(platform: Platform, make_user: MakeUser, login_as: LoginAs) -> None:
    analyst = await login_as(await make_user((Role.DATA_ANALYST, platform.org)))
    project_id = await _project(analyst, platform)
    api_user = await login_as(await make_user((Role.API_CONSUMER, platform.org)))
    denied = await api_user.post(
        "/api/v1/research/projects",
        json={
            "organization_id": str(platform.org),
            "synthetic": True,
            "title": "Nope",
            "research_question": "Should not be allowed at all.",
        },
    )
    assert denied.status_code == 403
    no_gold = await analyst.post(
        f"/api/v1/research/projects/{project_id}/analyses",
        json={"title": "Trend", "spec": {"type": "trend_test"}},
    )
    assert no_gold.json()["error"]["code"] == "no_approved_version"
    outsider_org = uuid.uuid4()
    assert (
        await analyst.get("/api/v1/research/catalog", params={"organization_id": str(outsider_org)})
    ).status_code == 404
