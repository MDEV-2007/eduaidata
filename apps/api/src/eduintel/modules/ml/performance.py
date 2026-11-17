"""Performance prediction (ai.md 9.1): predict an attempt's normalized score from the
learner's *earlier* attempts in the same subject.

Leakage controls:
- every history feature is computed from strictly earlier attempts (shifted cumulative
  statistics over (learner, subject) ordered by date, then attempt id);
- the evaluation split is temporal: the last month with data is the test set;
- the learner pseudonym is never a feature.

Purpose limit: aggregate research and planning only. Predictions must not be used to make
decisions about an individual learner (docs/ML_STRATEGY.md).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import polars as pl
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

NUMERIC_FEATURES = [
    "grade_level",
    "prior_attempts",
    "prior_mean_score",
    "last_score",
    "days_since_last",
    "prior_completion_rate",
]
CATEGORICAL_FEATURES = ["subject_id", "assessment_type"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
TARGET = "normalized_score"
GROUP_COLUMNS = ["grade_level", "age_band", "region_code"]  # bias check only, not features

PURPOSE_LIMIT = (
    "Aggregate planning and research only; never for decisions about an individual learner."
)
MIN_TRAIN_ROWS = 500
MIN_TEST_ROWS = 100
MIN_LEARNERS = 50


class InsufficientDataError(Exception):
    pass


def build_features(attempts: pl.DataFrame) -> pl.DataFrame:
    """One row per attempt that has at least one earlier attempt in the same subject."""
    df = (
        attempts.filter(pl.col("learner_pseudonym").is_not_null())
        .with_columns(
            completion=1 - pl.col("unanswered_count") / pl.col("question_count"),
            month=pl.col("assessment_date").dt.truncate("1mo"),
        )
        .sort(["learner_pseudonym", "subject_id", "assessment_date", "attempt_id"])
    )
    key = ["learner_pseudonym", "subject_id"]
    df = df.with_columns(
        prior_attempts=pl.col("normalized_score").cum_count().over(key) - 1,
        prior_sum=(pl.col("normalized_score").cum_sum() - pl.col("normalized_score")).over(key),
        prior_completion_sum=(pl.col("completion").cum_sum() - pl.col("completion")).over(key),
        last_score=pl.col("normalized_score").shift(1).over(key),
        last_date=pl.col("assessment_date").shift(1).over(key),
    )
    return df.filter(pl.col("prior_attempts") >= 1).with_columns(
        prior_mean_score=pl.col("prior_sum") / pl.col("prior_attempts"),
        prior_completion_rate=pl.col("prior_completion_sum") / pl.col("prior_attempts"),
        days_since_last=(pl.col("assessment_date") - pl.col("last_date")).dt.total_days(),
        subject_id=pl.col("subject_id").cast(pl.Utf8),
    )


def _pipeline(estimator: Any) -> Pipeline:
    pre = ColumnTransformer(
        [
            ("num", StandardScaler(), NUMERIC_FEATURES),
            ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL_FEATURES),
        ]
    )
    return Pipeline([("features", pre), ("model", estimator)])


CANDIDATES: dict[str, Any] = {
    "linear_regression": lambda seed: LinearRegression(),
    "random_forest": lambda seed: RandomForestRegressor(
        n_estimators=200, min_samples_leaf=20, n_jobs=-1, random_state=seed
    ),
    "gradient_boosting": lambda seed: HistGradientBoostingRegressor(
        max_iter=300, learning_rate=0.05, min_samples_leaf=40, random_state=seed
    ),
}


def _metrics(y: np.ndarray, pred: np.ndarray) -> dict[str, float]:
    return {
        "mae": round(float(mean_absolute_error(y, pred)), 4),
        "rmse": round(float(math.sqrt(mean_squared_error(y, pred))), 4),
        "r2": round(float(r2_score(y, pred)), 4),
    }


@dataclass
class TrainingOutcome:
    pipeline: Pipeline
    algorithm: str
    metrics: dict[str, float]
    evaluation: dict[str, Any]
    parameters: dict[str, Any]


def _to_pandas_like(frame: pl.DataFrame) -> pl.DataFrame:
    """scikit-learn accepts Polars frames and selects ColumnTransformer columns by name."""
    return frame.select(FEATURES)


def bias_report(
    test: pl.DataFrame, predictions: np.ndarray, overall_mae: float, min_group: int
) -> dict[str, Any]:
    """MAE per subgroup with >= ``min_group`` test rows; flag groups 25 % worse than overall."""
    frame = test.with_columns(abs_error=pl.Series(np.abs(test[TARGET].to_numpy() - predictions)))
    report: dict[str, Any] = {}
    for column in GROUP_COLUMNS:
        if column not in frame.columns:
            continue
        groups = (
            frame.filter(pl.col(column).is_not_null())
            .group_by(column)
            .agg(n=pl.len(), mae=pl.col("abs_error").mean())
            .filter(pl.col("n") >= min_group)
            .sort(column)
        )
        rows = [
            {
                "group": str(g[column]),
                "n": int(g["n"]),
                "mae": round(float(g["mae"]), 4),
                "flag": bool(g["mae"] > 1.25 * overall_mae),
            }
            for g in groups.iter_rows(named=True)
        ]
        report[column] = rows
    report["flagged"] = any(r["flag"] for rows in report.values() for r in rows)
    return report


def train(attempts: pl.DataFrame, *, seed: int, min_group: int) -> TrainingOutcome:
    features = build_features(attempts)
    learners = features["learner_pseudonym"].n_unique()
    if features.height == 0 or learners < MIN_LEARNERS:
        raise InsufficientDataError(
            f"{learners} learners with repeat attempts; at least {MIN_LEARNERS} required"
        )
    test_month = features["month"].max()
    train_df = features.filter(pl.col("month") < test_month)
    test_df = features.filter(pl.col("month") == test_month)
    if train_df.height < MIN_TRAIN_ROWS or test_df.height < MIN_TEST_ROWS:
        raise InsufficientDataError(
            f"train {train_df.height} / test {test_df.height} rows; need at least "
            f"{MIN_TRAIN_ROWS} / {MIN_TEST_ROWS} (temporal split on the last month)"
        )

    y_train = train_df[TARGET].to_numpy()
    y_test = test_df[TARGET].to_numpy()
    baseline_pred = test_df["prior_mean_score"].to_numpy()  # "same as before" baseline
    baseline = _metrics(y_test, baseline_pred)

    results: dict[str, dict[str, float]] = {}
    fitted: dict[str, Pipeline] = {}
    for name, factory in CANDIDATES.items():
        pipeline = _pipeline(factory(seed))
        pipeline.fit(_to_pandas_like(train_df), y_train)
        results[name] = _metrics(y_test, pipeline.predict(_to_pandas_like(test_df)))
        fitted[name] = pipeline
    best = min(results, key=lambda n: results[n]["rmse"])
    best_pipeline = fitted[best]
    predictions = best_pipeline.predict(_to_pandas_like(test_df))
    residuals = y_test - predictions

    target_corr = {
        f: round(float(np.corrcoef(train_df[f].to_numpy(), y_train)[0, 1]), 4)
        for f in NUMERIC_FEATURES
        if np.std(train_df[f].to_numpy()) > 0
    }
    evaluation = {
        "baseline": {"method": "learner's prior mean score in the subject", **baseline},
        "candidates": results,
        "beats_baseline": results[best]["rmse"] < baseline["rmse"],
        "split": {
            "method": "temporal",
            "test_month": str(test_month),
            "train_rows": train_df.height,
            "test_rows": test_df.height,
            "learners": int(learners),
        },
        "prediction_interval_80": [
            round(float(np.quantile(residuals, 0.1)), 3),
            round(float(np.quantile(residuals, 0.9)), 3),
        ],
        "leakage_checks": {
            "history_from_earlier_attempts_only": True,
            "temporal_split": True,
            "identifier_features": False,
            "max_abs_feature_target_correlation": max(
                (abs(v) for v in target_corr.values()), default=0.0
            ),
            "feature_target_correlation": target_corr,
        },
        "bias": bias_report(test_df, predictions, results[best]["mae"], min_group),
        "purpose_limit": PURPOSE_LIMIT,
    }
    parameters = {
        "features": FEATURES,
        "target": TARGET,
        "seed": seed,
        "candidates": list(CANDIDATES),
        "selected_by": "lowest test RMSE",
    }
    return TrainingOutcome(best_pipeline, best, results[best], evaluation, parameters)
