"""EduAI robustness (final pre-desktop audit): reproducibility, missing values, extreme
items, input validation and memory, on synthetic data only."""

from __future__ import annotations

import tracemalloc
from datetime import date, timedelta
from typing import Any

import numpy as np
import polars as pl
import pytest

from eduintel.modules.ml import irt, performance


def _responses(persons: int, items: int, seed: int, missing: float = 0.0) -> tuple[Any, Any]:
    rng = np.random.default_rng(seed)
    theta = rng.normal(0, 1, persons)
    b = np.linspace(-2, 2, items)
    p = 1 / (1 + np.exp(-(theta[:, None] - b[None, :])))
    x = (rng.random((persons, items)) < p).astype(float)
    if missing:
        x[rng.random((persons, items)) < missing] = np.nan
    return x, b


def test_rasch_is_deterministic() -> None:
    x, _ = _responses(400, 12, seed=3)
    first, second = irt.fit_rasch(x), irt.fit_rasch(x.copy())
    assert np.array_equal(first.difficulty, second.difficulty)
    assert first.log_likelihood == second.log_likelihood


def test_rasch_handles_missing_responses() -> None:
    x, b = _responses(1500, 15, seed=5, missing=0.4)  # 40 % not presented (NaN)
    result = irt.fit_rasch(x)
    assert result.converged
    assert np.all(np.isfinite(result.difficulty))
    assert np.corrcoef(result.difficulty, b)[0, 1] > 0.97
    assert result.responses.tolist() == (~np.isnan(x)).sum(0).tolist()


def test_rasch_keeps_extreme_items_finite() -> None:
    x, _ = _responses(300, 8, seed=7)
    x[:, 0] = 1.0  # everybody correct
    x[:, 1] = 0.0  # nobody correct
    result = irt.fit_rasch(x)
    assert np.all(np.isfinite(result.difficulty))
    assert np.all(np.isfinite(result.standard_error))
    assert result.difficulty[0] < result.difficulty[2] < result.difficulty[1]


def test_rasch_rejects_too_small_input() -> None:
    with pytest.raises(ValueError):
        irt.fit_rasch(np.array([[1.0, 0.0]]))
    with pytest.raises(ValueError):
        irt.fit_rasch(np.array([[1.0], [0.0]]))


def test_rasch_memory_is_bounded() -> None:
    x, _ = _responses(20_000, 40, seed=11, missing=0.5)
    tracemalloc.start()
    irt.fit_rasch(x)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert peak < 400 * 1024 * 1024  # 20k persons x 40 items x 41 nodes stays well below


def _attempts(learners: int, per_learner: int, seed: int) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    rows: list[dict[str, Any]] = []
    start = date(2026, 1, 1)
    for learner in range(learners):
        ability = rng.normal(60, 12)
        for n in range(per_learner):
            day = start + timedelta(days=int(n * 90 / per_learner) + int(rng.integers(0, 3)))
            rows.append(
                {
                    "attempt_id": f"a{learner}-{n}",
                    "learner_pseudonym": f"p{learner}",
                    "subject_id": "math" if n % 2 else "physics",
                    "grade_level": 10,
                    "assessment_type": "mock" if n % 3 else "practice",
                    "assessment_date": day,
                    "question_count": 30,
                    "unanswered_count": int(rng.integers(0, 5)),
                    "normalized_score": float(np.clip(ability + rng.normal(0, 8), 0, 100)),
                }
            )
    return pl.DataFrame(rows)


def test_training_is_reproducible_with_a_seed() -> None:
    frame = _attempts(learners=120, per_learner=12, seed=2)
    first = performance.train(frame, seed=42, min_group=10)
    second = performance.train(frame, seed=42, min_group=10)
    assert first.algorithm == second.algorithm
    assert first.metrics == second.metrics


def test_training_ignores_rows_without_a_learner() -> None:
    frame = _attempts(learners=120, per_learner=12, seed=4)
    with_nulls = pl.concat(
        [
            frame,
            frame.head(50).with_columns(learner_pseudonym=pl.lit(None, dtype=pl.Utf8)),
        ]
    )
    assert performance.build_features(with_nulls).height == performance.build_features(frame).height
    outcome = performance.train(with_nulls, seed=42, min_group=10)
    assert np.isfinite(outcome.metrics["rmse"])


def test_training_refuses_a_single_month() -> None:
    frame = _attempts(learners=80, per_learner=6, seed=6).with_columns(
        assessment_date=pl.lit(date(2026, 3, 15))
    )
    with pytest.raises(performance.InsufficientDataError):
        performance.train(frame, seed=1, min_group=10)
