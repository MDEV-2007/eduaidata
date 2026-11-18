"""EduAI lifecycle: request training -> train (worker) -> review -> deploy -> inference."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import polars as pl
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eduintel.core.config import Settings
from eduintel.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from eduintel.core.observability import INFERENCE_LATENCY
from eduintel.modules.audit.service import ActorType, AuditContext, record
from eduintel.modules.datasets.service import approved_training_version
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.ingestion.queue import JobQueue
from eduintel.modules.ingestion.storage import ObjectStore
from eduintel.modules.ml import irt, performance
from eduintel.modules.ml.models import (
    ApprovalStatus,
    DeploymentStatus,
    ItemCalibration,
    ModelTask,
    ModelVersion,
    TrainingStatus,
)

logger = logging.getLogger(__name__)
SYSTEM = AuditContext(ActorType.SYSTEM, None, None, None)

# Silver datasets each task trains on (must be approved for ML use).
TRAINING_DATA: dict[ModelTask, tuple[str, ...]] = {
    ModelTask.PERFORMANCE_PREDICTION: ("assessment_attempts",),
    ModelTask.QUESTION_CALIBRATION: ("question_responses",),
}
MIN_CALIBRATION_ATTEMPTS = 200
MIN_ITEM_RESPONSES = 30
FIT_RANGE = (0.7, 1.3)  # acceptable infit/outfit mean-square


# --------------------------------------------------------------------------- requests


async def request_training(
    session: AsyncSession,
    queue: JobQueue,
    settings: Settings,
    ctx: AuditContext,
    principal: Principal,
    *,
    organization_id: uuid.UUID,
    is_synthetic: bool,
    task: ModelTask,
) -> ModelVersion:
    if not principal.has(Permission.MODEL_TRAIN, organization_id):
        raise PermissionDeniedError("Missing permission: model:train")
    dataset_versions = []
    for name in TRAINING_DATA[task]:
        version = await approved_training_version(
            session, organization_id=organization_id, name=name, is_synthetic=is_synthetic
        )
        if version is None:
            raise AppError(
                f"The current '{name}' silver version is not approved for ML training",
                code="training_data_not_approved",
            )
        dataset_versions.append(str(version.id))
    number = (
        await session.scalar(
            select(func.coalesce(func.max(ModelVersion.version), 0)).where(
                ModelVersion.organization_id == organization_id,
                ModelVersion.is_synthetic == is_synthetic,
                ModelVersion.task == task.value,
            )
        )
        or 0
    ) + 1
    model = ModelVersion(
        id=uuid.uuid4(),
        organization_id=organization_id,
        is_synthetic=is_synthetic,
        task=task.value,
        version=number,
        training_status=TrainingStatus.QUEUED.value,
        approval_status=ApprovalStatus.NOT_REVIEWABLE.value,
        deployment_status=DeploymentStatus.NOT_DEPLOYED.value,
        training_dataset_version_ids=dataset_versions,
        parameters={},
        metrics={},
        evaluation={},
        code_version=settings.code_version,
        trained_by=principal.user_id,
    )
    session.add(model)
    record(
        session,
        ctx,
        action="model.training_requested",
        organization_id=organization_id,
        resource_type="model_version",
        resource_id=model.id,
        metadata={"task": task.value, "version": number, "synthetic": is_synthetic},
    )
    await session.commit()
    await queue.enqueue_training(model.id)
    return model


def _read_scope(principal: Principal) -> frozenset[uuid.UUID] | None:
    scopes = [
        principal.scope(p)
        for p in (Permission.GOLD_READ, Permission.MODEL_TRAIN, Permission.MODEL_APPROVE)
    ]
    if any(s.all_orgs for s in scopes):
        return None
    orgs = frozenset().union(*(s.org_ids for s in scopes))
    if not orgs:
        raise PermissionDeniedError("Missing permission: gold:read")
    return orgs


async def list_versions(
    session: AsyncSession, principal: Principal, *, organization_id: uuid.UUID | None
) -> Sequence[ModelVersion]:
    scope = _read_scope(principal)
    stmt = select(ModelVersion).order_by(ModelVersion.created_at.desc()).limit(200)
    if scope is not None:
        stmt = stmt.where(ModelVersion.organization_id.in_(scope))
    if organization_id is not None:
        stmt = stmt.where(ModelVersion.organization_id == organization_id)
    return (await session.scalars(stmt)).all()


async def get_version(
    session: AsyncSession, principal: Principal, version_id: uuid.UUID, *, lock: bool = False
) -> ModelVersion:
    scope = _read_scope(principal)
    model = await session.get(ModelVersion, version_id, with_for_update=lock)
    if model is None or (scope is not None and model.organization_id not in scope):
        raise NotFoundError("Model version not found")
    return model


async def calibrations(session: AsyncSession, version_id: uuid.UUID) -> Sequence[ItemCalibration]:
    stmt = (
        select(ItemCalibration)
        .where(ItemCalibration.model_version_id == version_id)
        .order_by(ItemCalibration.difficulty.desc())
    )
    return (await session.scalars(stmt)).all()


async def review(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    version_id: uuid.UUID,
    approve: bool,
) -> ModelVersion:
    model = await get_version(session, principal, version_id, lock=True)
    if not principal.has(Permission.MODEL_APPROVE, model.organization_id):
        raise PermissionDeniedError("Missing permission: model:approve")
    if model.approval_status != ApprovalStatus.PENDING_REVIEW.value:
        raise ConflictError(f"Model version is {model.approval_status}")
    if approve:
        if not model.is_synthetic and model.trained_by == principal.user_id:
            raise PermissionDeniedError("A model cannot be approved by the person who trained it")
        if model.evaluation.get("beats_baseline") is False:
            raise ConflictError("The model does not beat its baseline; it cannot be approved")
        if model.evaluation.get("bias", {}).get("flagged"):
            raise ConflictError("Subgroup error disparity is flagged; it cannot be approved")
        if model.evaluation.get("fit", {}).get("converged") is False:
            raise ConflictError("Calibration did not converge; it cannot be approved")
    model.approval_status = (ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED).value
    model.reviewed_by = principal.user_id
    model.reviewed_at = datetime.now(UTC)
    record(
        session,
        ctx,
        action="model.approved" if approve else "model.rejected",
        organization_id=model.organization_id,
        resource_type="model_version",
        resource_id=model.id,
        metadata={"task": model.task, "version": model.version},
    )
    await session.commit()
    return model


async def deploy(
    session: AsyncSession, ctx: AuditContext, principal: Principal, *, version_id: uuid.UUID
) -> ModelVersion:
    model = await get_version(session, principal, version_id, lock=True)
    if not principal.has(Permission.MODEL_APPROVE, model.organization_id):
        raise PermissionDeniedError("Missing permission: model:approve")
    if model.approval_status != ApprovalStatus.APPROVED.value:
        raise ConflictError("Only approved model versions can be deployed")
    if model.deployment_status == DeploymentStatus.DEPLOYED.value:
        return model
    await session.execute(
        update(ModelVersion)
        .where(
            ModelVersion.organization_id == model.organization_id,
            ModelVersion.is_synthetic == model.is_synthetic,
            ModelVersion.task == model.task,
            ModelVersion.deployment_status == DeploymentStatus.DEPLOYED.value,
        )
        .values(deployment_status=DeploymentStatus.RETIRED.value)
    )
    await session.flush()
    model.deployment_status = DeploymentStatus.DEPLOYED.value
    model.deployed_at = datetime.now(UTC)
    record(
        session,
        ctx,
        action="model.deployed",
        organization_id=model.organization_id,
        resource_type="model_version",
        resource_id=model.id,
        metadata={"task": model.task, "version": model.version},
    )
    await session.commit()
    return model


async def deployed_calibration(
    session: AsyncSession, *, organization_id: uuid.UUID, is_synthetic: bool
) -> dict[uuid.UUID, ItemCalibration]:
    version_id = await session.scalar(
        select(ModelVersion.id).where(
            ModelVersion.organization_id == organization_id,
            ModelVersion.is_synthetic == is_synthetic,
            ModelVersion.task == ModelTask.QUESTION_CALIBRATION.value,
            ModelVersion.deployment_status == DeploymentStatus.DEPLOYED.value,
        )
    )
    if version_id is None:
        return {}
    return {c.question_id: c for c in await calibrations(session, version_id)}


# --------------------------------------------------------------------------- inference


def _clip(value: float) -> float:
    return max(0.0, min(100.0, value))


@dataclass(frozen=True, slots=True)
class PredictionInput:
    subject_id: uuid.UUID
    grade_level: int
    assessment_type: str
    prior_attempts: int
    prior_mean_score: float
    last_score: float
    days_since_last: int
    prior_completion_rate: float


_loaded: dict[uuid.UUID, Any] = {}


async def _load_pipeline(store: ObjectStore, model: ModelVersion) -> Any:
    if model.id in _loaded:
        return _loaded[model.id]
    if not model.artifact_key or not model.artifact_sha256:
        raise ConflictError("Model artifact missing")
    with tempfile.TemporaryDirectory(prefix="ei-model-") as tmp:
        path = Path(tmp) / "model.joblib"
        await store.download(model.artifact_key, path)
        # Artifacts are written only by the worker; refuse anything that changed since.
        if hashlib.sha256(path.read_bytes()).hexdigest() != model.artifact_sha256:
            raise ConflictError("Model artifact checksum mismatch")
        pipeline = await asyncio.to_thread(joblib.load, path)
    _loaded[model.id] = pipeline
    return pipeline


async def predict(
    session: AsyncSession,
    store: ObjectStore,
    principal: Principal,
    *,
    version_id: uuid.UUID,
    features: PredictionInput,
) -> dict[str, Any]:
    model = await get_version(session, principal, version_id)
    if not principal.has(Permission.GOLD_READ, model.organization_id):
        raise NotFoundError("Model version not found")
    if model.task != ModelTask.PERFORMANCE_PREDICTION.value:
        raise ConflictError("Only performance prediction models serve predictions")
    if model.deployment_status != DeploymentStatus.DEPLOYED.value:
        raise ConflictError("Model version is not deployed")
    return await score(store, model, features)


async def deployed_model(
    session: AsyncSession, *, organization_id: uuid.UUID, is_synthetic: bool, task: ModelTask
) -> ModelVersion | None:
    return await session.scalar(
        select(ModelVersion).where(
            ModelVersion.organization_id == organization_id,
            ModelVersion.is_synthetic == is_synthetic,
            ModelVersion.task == task.value,
            ModelVersion.deployment_status == DeploymentStatus.DEPLOYED.value,
        )
    )


async def score(
    store: ObjectStore, model: ModelVersion, features: PredictionInput
) -> dict[str, Any]:
    """Run a deployed performance model on one hypothetical profile."""
    pipeline = await _load_pipeline(store, model)
    row = {
        "grade_level": [features.grade_level],
        "prior_attempts": [features.prior_attempts],
        "prior_mean_score": [features.prior_mean_score],
        "last_score": [features.last_score],
        "days_since_last": [features.days_since_last],
        "prior_completion_rate": [features.prior_completion_rate],
        "subject_id": [str(features.subject_id)],
        "assessment_type": [features.assessment_type],
    }
    started = datetime.now(UTC)
    value = float(pipeline.predict(pl.DataFrame(row).select(performance.FEATURES))[0])
    latency_ms = (datetime.now(UTC) - started).total_seconds() * 1000
    INFERENCE_LATENCY.labels(task=model.task).observe(latency_ms / 1000)
    low, high = model.evaluation.get("prediction_interval_80", [None, None])
    logger.info("inference", extra={"model_version": str(model.id), "latency_ms": latency_ms})
    return {
        "model_version_id": str(model.id),
        "model_version": model.version,
        "synthetic": model.is_synthetic,
        "predicted_score": round(_clip(value), 2),
        "interval_80": [round(_clip(value + low), 2), round(_clip(value + high), 2)]
        if low is not None and high is not None
        else None,
        "purpose_limit": model.evaluation.get("purpose_limit", performance.PURPOSE_LIMIT),
    }


# --------------------------------------------------------------------------- training (worker)


@dataclass(frozen=True, slots=True)
class TrainingDeps:
    settings: Settings
    sessionmaker: async_sessionmaker[AsyncSession]
    store: ObjectStore
    clickhouse: Any


class InsufficientTrainingDataError(Exception):
    pass


async def _fetch(deps: TrainingDeps, sql: str, params: dict[str, Any]) -> pl.DataFrame:
    result = await deps.clickhouse.query(sql, parameters=params)
    columns = list(result.column_names)
    data: dict[str, list[Any]] = {c: [] for c in columns}
    for row in result.result_rows:
        for column, value in zip(columns, row, strict=True):
            data[column].append(str(value) if isinstance(value, uuid.UUID) else value)
    return pl.DataFrame(data, strict=False)


_SAMPLE = "cityHash64(ifNull(learner_pseudonym, toString(attempt_id))) % 1000 < {permille:UInt32}"


async def _permille(deps: TrainingDeps, table: str, params: dict[str, Any]) -> int:
    """Deterministic learner sample so training never loads more than the row cap."""
    result = await deps.clickhouse.query(
        f"SELECT count() FROM ei_silver.{table} FINAL "
        "WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool}",
        parameters=params,
    )
    rows = int(result.result_rows[0][0])
    cap = deps.settings.ml_max_training_rows
    return 1000 if rows <= cap else max(1, int(1000 * cap / rows))


async def _train_performance(deps: TrainingDeps, model: ModelVersion) -> dict[str, Any]:
    params: dict[str, Any] = {"org": model.organization_id, "synthetic": model.is_synthetic}
    params["permille"] = await _permille(deps, "assessment_attempts", params)
    frame = await _fetch(
        deps,
        "SELECT attempt_id, learner_pseudonym, subject_id, grade_level, assessment_type, "
        "assessment_date, question_count, unanswered_count, normalized_score, age_band, "
        "region_code FROM ei_silver.assessment_attempts FINAL "
        f"WHERE organization_id = {{org:UUID}} AND is_synthetic = {{synthetic:Bool}} AND {_SAMPLE}",
        params,
    )
    if frame.height == 0:
        raise InsufficientTrainingDataError("No attempts in silver")
    frame = frame.with_columns(
        pl.col("normalized_score").cast(pl.Float64),
        pl.col("attempt_id").cast(pl.Utf8),
        pl.col("subject_id").cast(pl.Utf8),
    )
    try:
        outcome = await asyncio.to_thread(
            performance.train, frame, seed=17, min_group=deps.settings.gold_min_cell_size
        )
    except performance.InsufficientDataError as exc:
        raise InsufficientTrainingDataError(str(exc)) from exc
    with tempfile.TemporaryDirectory(prefix="ei-train-") as tmp:
        path = Path(tmp) / "model.joblib"
        await asyncio.to_thread(joblib.dump, outcome.pipeline, path)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        key = f"models/{model.organization_id}/{model.id}/model.joblib"
        await deps.store.put_file(key, path)
    return {
        "algorithm": outcome.algorithm,
        "metrics": outcome.metrics,
        "evaluation": {**outcome.evaluation, "sample_permille": params["permille"]},
        "parameters": outcome.parameters,
        "artifact_key": key,
        "artifact_sha256": sha,
    }


def item_id(question_id: uuid.UUID, version: int | None) -> uuid.UUID:
    """Calibration item key (G4): the question itself for answers given before versioning
    (version NULL/0), otherwise one item per content version, so a question edited after
    students answered it is never pooled with its earlier wording or key."""
    if not version:
        return question_id
    return uuid.uuid5(question_id, f"v{version}")


async def _train_calibration(
    deps: TrainingDeps, model: ModelVersion, session: AsyncSession
) -> dict[str, Any]:
    params: dict[str, Any] = {"org": model.organization_id, "synthetic": model.is_synthetic}
    params["permille"] = await _permille(deps, "question_responses", params)
    frame = await _fetch(
        deps,
        "SELECT attempt_id, question_id, question_version, subject_id, is_correct "
        "FROM ei_silver.question_responses FINAL "
        f"WHERE organization_id = {{org:UUID}} AND is_synthetic = {{synthetic:Bool}} AND {_SAMPLE}",
        params,
    )
    if frame.height == 0:
        raise InsufficientTrainingDataError("No responses in silver")
    frame = frame.with_columns(
        pl.struct(["question_id", "question_version"])
        .map_elements(
            lambda r: str(item_id(uuid.UUID(str(r["question_id"])), r["question_version"])),
            return_dtype=pl.Utf8,
        )
        .alias("item_id")
    )
    subjects: dict[str, Any] = {}
    item_rows: list[dict[str, Any]] = []
    for subject_id, part in frame.group_by("subject_id"):
        attempts = part["attempt_id"].unique()
        if attempts.len() < MIN_CALIBRATION_ATTEMPTS:
            subjects[str(subject_id[0])] = {
                "status": "insufficient_data",
                "attempts": attempts.len(),
            }
            continue
        counts = part.group_by("item_id").len()
        keep = counts.filter(pl.col("len") >= MIN_ITEM_RESPONSES)["item_id"]
        usable = part.filter(pl.col("item_id").is_in(keep.implode()))
        pivot = usable.with_columns(
            pl.col("is_correct").cast(pl.Float64), pl.col("attempt_id").cast(pl.Utf8)
        ).pivot(on="item_id", index="attempt_id", values="is_correct", aggregate_function="first")
        questions = [c for c in pivot.columns if c != "attempt_id"]
        matrix = pivot.select(questions).to_numpy().astype(np.float64)
        result = await asyncio.to_thread(irt.fit_rasch, matrix)
        misfit = int(
            (
                (result.infit < FIT_RANGE[0])
                | (result.infit > FIT_RANGE[1])
                | (result.outfit < FIT_RANGE[0])
                | (result.outfit > FIT_RANGE[1])
            ).sum()
        )
        subjects[str(subject_id[0])] = {
            "status": "calibrated",
            "attempts": int(matrix.shape[0]),
            "items": len(questions),
            "reliability": round(result.reliability, 4),
            "iterations": result.iterations,
            "converged": result.converged,
            "misfit_items": misfit,
        }
        for index, question in enumerate(questions):
            item_rows.append(
                {
                    "question_id": uuid.UUID(str(question)),
                    "subject_id": uuid.UUID(str(subject_id[0])),
                    "difficulty": float(result.difficulty[index]),
                    "standard_error": float(result.standard_error[index]),
                    "infit": float(result.infit[index]),
                    "outfit": float(result.outfit[index]),
                    "responses": int(result.responses[index]),
                }
            )
    if not item_rows:
        raise InsufficientTrainingDataError(
            f"No subject has {MIN_CALIBRATION_ATTEMPTS} attempts with items of "
            f"{MIN_ITEM_RESPONSES}+ responses"
        )
    await session.execute(
        delete(ItemCalibration).where(ItemCalibration.model_version_id == model.id)
    )
    session.add_all(ItemCalibration(model_version_id=model.id, **row) for row in item_rows)
    converged = all(s.get("converged", True) for s in subjects.values())
    payload = json.dumps(
        [
            {**r, "question_id": str(r["question_id"]), "subject_id": str(r["subject_id"])}
            for r in item_rows
        ]
    ).encode()
    with tempfile.TemporaryDirectory(prefix="ei-train-") as tmp:
        path = Path(tmp) / "calibration.json"
        path.write_bytes(payload)
        key = f"models/{model.organization_id}/{model.id}/calibration.json"
        await deps.store.put_file(key, path)
    calibrated = [s for s in subjects.values() if s["status"] == "calibrated"]
    return {
        "algorithm": "rasch_mml_em",
        "metrics": {
            "items": len(item_rows),
            "misfit_items": sum(s["misfit_items"] for s in calibrated),
            "mean_reliability": round(float(np.mean([s["reliability"] for s in calibrated])), 4),
        },
        "evaluation": {
            "subjects": subjects,
            "fit": {"converged": converged, "acceptable_mean_square": list(FIT_RANGE)},
            "missing_data": "unanswered items treated as not presented",
            "sample_permille": params["permille"],
        },
        "parameters": {
            "model": "Rasch (1PL)",
            "estimation": "marginal maximum likelihood, EM, 41-point quadrature, N(0,1) prior",
            "min_attempts_per_subject": MIN_CALIBRATION_ATTEMPTS,
            "min_responses_per_item": MIN_ITEM_RESPONSES,
        },
        "artifact_key": key,
        "artifact_sha256": hashlib.sha256(payload).hexdigest(),
    }


async def train_model(deps: TrainingDeps, version_id: uuid.UUID) -> None:
    async with deps.sessionmaker() as session:
        model = await session.get(ModelVersion, version_id, with_for_update=True)
        if model is None or model.training_status != TrainingStatus.QUEUED.value:
            return
        model.training_status = TrainingStatus.TRAINING.value
        model.started_at = datetime.now(UTC)
        await session.commit()

    async with deps.sessionmaker() as session:
        model = await session.get(ModelVersion, version_id, with_for_update=True)
        if model is None:
            return
        task = ModelTask(model.task)
        status, error, outcome = TrainingStatus.TRAINED, None, None
        try:
            for name, expected in zip(
                TRAINING_DATA[task], model.training_dataset_version_ids, strict=True
            ):
                current = await approved_training_version(
                    session,
                    organization_id=model.organization_id,
                    name=name,
                    is_synthetic=model.is_synthetic,
                )
                if current is None or str(current.id) != expected:
                    raise InsufficientTrainingDataError(
                        "Training data changed since the request; request again"
                    )
            if task is ModelTask.PERFORMANCE_PREDICTION:
                outcome = await _train_performance(deps, model)
            else:
                outcome = await _train_calibration(deps, model, session)
        except InsufficientTrainingDataError as exc:
            status, error = TrainingStatus.INSUFFICIENT_DATA, str(exc)
        except Exception:
            logger.exception("training failed", extra={"model_version": str(version_id)})
            status, error = TrainingStatus.FAILED, "Training failed; see worker logs"
        if outcome:
            model.algorithm = outcome["algorithm"]
            model.metrics = outcome["metrics"]
            model.evaluation = outcome["evaluation"]
            model.parameters = outcome["parameters"]
            model.artifact_key = outcome["artifact_key"]
            model.artifact_sha256 = outcome["artifact_sha256"]
        model.training_status = status.value
        model.approval_status = (
            ApprovalStatus.PENDING_REVIEW
            if status is TrainingStatus.TRAINED
            else ApprovalStatus.NOT_REVIEWABLE
        ).value
        model.error_message = error
        model.finished_at = datetime.now(UTC)
        record(
            session,
            SYSTEM,
            action="model.trained",
            organization_id=model.organization_id,
            resource_type="model_version",
            resource_id=model.id,
            metadata={"task": model.task, "status": status.value},
        )
        await session.commit()
