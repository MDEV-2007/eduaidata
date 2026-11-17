"""EduAI: IRT recovery, leakage-safe features, training policy, model lifecycle."""

from __future__ import annotations

import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest
from httpx import AsyncClient

from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.ml import irt, performance
from eduintel.modules.ml.service import TrainingDeps, train_model
from eduintel.synthetic import SUBJECTS, generate, item_difficulties

from .conftest import LoginAs, MakeUser
from .test_analytics import _approve_current, _import_synthetic, _q
from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    ch,
    deps,
    platform,
)

# --------------------------------------------------------------------------- unit


def test_rasch_recovers_generator_difficulties(tmp_path: Path) -> None:
    generate(tmp_path, seed=13, learners=500, months=3)
    truth = item_difficulties(13)
    rows = [json.loads(line) for line in (tmp_path / "question_responses.jsonl").open()]
    frame = pl.DataFrame(rows).filter(pl.col("subject_key") == SUBJECTS[0])
    pivot = frame.with_columns(pl.col("is_correct").cast(pl.Float64)).pivot(
        on="question_key", index="attempt_key", values="is_correct", aggregate_function="first"
    )
    items = [c for c in pivot.columns if c != "attempt_key"]
    result = irt.fit_rasch(pivot.select(items).to_numpy().astype(np.float64))
    expected = np.array([truth[(SUBJECTS[0], int(i.split("-q")[1]))] for i in items])
    assert result.converged
    # Abilities drift upward over months, so the scale shifts; compare shape, not offset.
    assert np.corrcoef(result.difficulty, expected)[0, 1] > 0.95
    assert 0.7 < float(np.mean(result.infit)) < 1.3


def _attempt(n: int, day: int, score: float) -> dict[str, Any]:
    return {
        "attempt_id": f"a{n}",
        "learner_pseudonym": "p1",
        "subject_id": "math",
        "grade_level": 10,
        "assessment_type": "mock",
        "assessment_date": date(2026, 1, day),
        "question_count": 20,
        "unanswered_count": 0,
        "normalized_score": score,
    }


def test_features_use_only_earlier_attempts() -> None:
    frame = pl.DataFrame([_attempt(3, 20, 90.0), _attempt(1, 1, 10.0), _attempt(2, 10, 50.0)])
    features = performance.build_features(frame).sort("assessment_date")
    assert features["attempt_id"].to_list() == ["a2", "a3"]  # first attempt has no history
    assert features["prior_mean_score"].to_list() == [10.0, 30.0]
    assert features["last_score"].to_list() == [10.0, 50.0]
    assert features["days_since_last"].to_list() == [9, 10]
    assert "learner_pseudonym" not in performance.FEATURES


def test_training_refuses_too_little_data() -> None:
    frame = pl.DataFrame([_attempt(n, n + 1, 50.0) for n in range(5)])
    with pytest.raises(performance.InsufficientDataError):
        performance.train(frame, seed=1, min_group=10)


# --------------------------------------------------------------------------- lifecycle


async def _approve_silver(p: Platform) -> None:
    datasets = (
        await p.admin.get("/api/v1/datasets", params={"organization_id": str(p.org)})
    ).json()
    for d in datasets:
        if d["layer"] == "silver":
            r = await p.admin.post(
                f"/api/v1/datasets/versions/{d['current_version']['id']}/approve"
            )
            assert r.status_code == 200, r.text


async def _request(client: AsyncClient, p: Platform, task: str) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/ml/training-runs",
        json={"organization_id": str(p.org), "synthetic": True, "task": task},
    )
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.mark.clickhouse
async def test_model_lifecycle_end_to_end(
    platform: Platform,
    deps: PipelineDeps,
    make_user: MakeUser,
    login_as: LoginAs,
    tmp_path: Path,
) -> None:
    await _import_synthetic(platform, deps, tmp_path, seed=31, learners=500, months=4)
    engineer = await login_as(await make_user((Role.ML_ENGINEER, platform.org)))
    analyst = await login_as(await make_user((Role.DATA_ANALYST, platform.org)))

    # Training needs silver explicitly approved for ML use.
    blocked = await engineer.post(
        "/api/v1/ml/training-runs",
        json={
            "organization_id": str(platform.org),
            "synthetic": True,
            "task": "performance_prediction",
        },
    )
    assert blocked.json()["error"]["code"] == "training_data_not_approved"
    denied = await analyst.post(
        "/api/v1/ml/training-runs",
        json={
            "organization_id": str(platform.org),
            "synthetic": True,
            "task": "performance_prediction",
        },
    )
    assert denied.status_code == 403
    await _approve_silver(platform)

    training = TrainingDeps(deps.settings, deps.sessionmaker, deps.store, deps.clickhouse)
    perf = await _request(engineer, platform, "performance_prediction")
    calib = await _request(engineer, platform, "question_calibration")
    for model in (perf, calib):
        await train_model(training, uuid.UUID(model["id"]))

    perf = (await engineer.get(f"/api/v1/ml/versions/{perf['id']}")).json()
    assert perf["training_status"] == "trained", perf["error_message"]
    assert perf["approval_status"] == "pending_review"
    evaluation = perf["evaluation"]
    assert evaluation["beats_baseline"] is True
    assert evaluation["split"]["method"] == "temporal"
    assert evaluation["leakage_checks"]["max_abs_feature_target_correlation"] < 0.99
    assert set(perf["metrics"]) == {"mae", "rmse", "r2"}
    assert perf["training_dataset_version_ids"]

    calib = (await engineer.get(f"/api/v1/ml/versions/{calib['id']}")).json()
    assert calib["training_status"] == "trained", calib["error_message"]
    assert calib["metrics"]["items"] == 120

    # Engineers train but cannot approve; predictions need approval AND deployment.
    assert (await engineer.post(f"/api/v1/ml/versions/{perf['id']}/approve")).status_code == 403
    for model in (perf, calib):
        approved = await platform.admin.post(f"/api/v1/ml/versions/{model['id']}/approve")
        assert approved.status_code == 200, approved.text
    features = {
        "subject_id": str(uuid.uuid5(platform.source, "math")),
        "grade_level": 10,
        "assessment_type": "mock",
        "prior_attempts": 3,
        "prior_mean_score": 60.0,
        "last_score": 65.0,
        "days_since_last": 20,
        "prior_completion_rate": 0.95,
    }
    not_deployed = await analyst.post(f"/api/v1/ml/versions/{perf['id']}/predict", json=features)
    assert not_deployed.status_code == 409
    for model in (perf, calib):
        deployed = await platform.admin.post(f"/api/v1/ml/versions/{model['id']}/deploy")
        assert deployed.json()["deployment_status"] == "deployed"

    prediction = (
        await analyst.post(f"/api/v1/ml/versions/{perf['id']}/predict", json=features)
    ).json()
    assert 0 <= prediction["predicted_score"] <= 100
    assert prediction["synthetic"] is True
    assert "individual" in prediction["purpose_limit"]

    # Calibrated difficulties surface in question analytics once gold is published.
    await _approve_current(platform)
    questions = (await analyst.get("/api/v1/analytics/questions", params=_q(platform))).json()
    statuses = {q["calibration_status"] for q in questions["data"]}
    assert statuses <= {"calibrated", "misfit"}
    assert all(q["irt_difficulty"] is not None for q in questions["data"])

    # A second deployment retires the first.
    perf2 = await _request(engineer, platform, "performance_prediction")
    await train_model(training, uuid.UUID(perf2["id"]))
    await platform.admin.post(f"/api/v1/ml/versions/{perf2['id']}/approve")
    await platform.admin.post(f"/api/v1/ml/versions/{perf2['id']}/deploy")
    first = (await engineer.get(f"/api/v1/ml/versions/{perf['id']}")).json()
    assert first["deployment_status"] == "retired"
