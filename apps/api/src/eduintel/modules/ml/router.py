from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, ConfigDict, Field

from eduintel.api.deps import (
    JobQueueDep,
    ObjectStoreDep,
    PrincipalDep,
    SessionDep,
    SettingsDep,
    UserContextDep,
)
from eduintel.modules.ml import service
from eduintel.modules.ml.models import ModelTask

router = APIRouter(prefix="/ml", tags=["ml"])


class ModelVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: uuid.UUID
    organization_id: uuid.UUID
    is_synthetic: bool
    task: ModelTask
    version: int
    algorithm: str | None
    training_status: str
    approval_status: str
    deployment_status: str
    training_dataset_version_ids: list[str]
    parameters: dict[str, Any]
    metrics: dict[str, Any]
    evaluation: dict[str, Any]
    artifact_sha256: str | None
    code_version: str
    error_message: str | None
    trained_by: uuid.UUID | None
    reviewed_by: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None
    reviewed_at: datetime | None
    deployed_at: datetime | None


class TrainingRequest(BaseModel):
    organization_id: uuid.UUID
    synthetic: bool = False
    task: ModelTask


class CalibrationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    question_id: uuid.UUID
    subject_id: uuid.UUID
    difficulty: float
    standard_error: float
    infit: float
    outfit: float
    responses: int


class PredictionRequest(BaseModel):
    subject_id: uuid.UUID
    grade_level: int = Field(ge=0, le=12)
    assessment_type: str = Field(max_length=20)
    prior_attempts: int = Field(ge=1, le=10_000)
    prior_mean_score: float = Field(ge=0, le=100)
    last_score: float = Field(ge=0, le=100)
    days_since_last: int = Field(ge=0, le=3650)
    prior_completion_rate: float = Field(ge=0, le=1)


@router.post("/training-runs", response_model=ModelVersionOut, status_code=status.HTTP_202_ACCEPTED)
async def request_training(
    body: TrainingRequest,
    session: SessionDep,
    queue: JobQueueDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> ModelVersionOut:
    model = await service.request_training(
        session,
        queue,
        settings,
        ctx,
        principal,
        organization_id=body.organization_id,
        is_synthetic=body.synthetic,
        task=body.task,
    )
    return ModelVersionOut.model_validate(model)


@router.get("/versions", response_model=list[ModelVersionOut])
async def list_versions(
    session: SessionDep, principal: PrincipalDep, organization_id: uuid.UUID | None = None
) -> list[ModelVersionOut]:
    versions = await service.list_versions(session, principal, organization_id=organization_id)
    return [ModelVersionOut.model_validate(v) for v in versions]


@router.get("/versions/{version_id}", response_model=ModelVersionOut)
async def get_version(
    version_id: uuid.UUID, session: SessionDep, principal: PrincipalDep
) -> ModelVersionOut:
    return ModelVersionOut.model_validate(await service.get_version(session, principal, version_id))


@router.get("/versions/{version_id}/calibrations", response_model=list[CalibrationOut])
async def list_calibrations(
    version_id: uuid.UUID,
    session: SessionDep,
    principal: PrincipalDep,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> list[CalibrationOut]:
    model = await service.get_version(session, principal, version_id)
    rows = await service.calibrations(session, model.id)
    return [CalibrationOut.model_validate(r) for r in rows[:limit]]


@router.post("/versions/{version_id}/approve", response_model=ModelVersionOut)
async def approve(
    version_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ModelVersionOut:
    model = await service.review(session, ctx, principal, version_id=version_id, approve=True)
    return ModelVersionOut.model_validate(model)


@router.post("/versions/{version_id}/reject", response_model=ModelVersionOut)
async def reject(
    version_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ModelVersionOut:
    model = await service.review(session, ctx, principal, version_id=version_id, approve=False)
    return ModelVersionOut.model_validate(model)


@router.post("/versions/{version_id}/deploy", response_model=ModelVersionOut)
async def deploy(
    version_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> ModelVersionOut:
    model = await service.deploy(session, ctx, principal, version_id=version_id)
    return ModelVersionOut.model_validate(model)


@router.post("/versions/{version_id}/predict")
async def predict(
    version_id: uuid.UUID,
    body: PredictionRequest,
    session: SessionDep,
    store: ObjectStoreDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    """Score a hypothetical learner profile. No learner lookup exists, by design."""
    return await service.predict(
        session,
        store,
        principal,
        version_id=version_id,
        features=service.PredictionInput(**body.model_dump()),
    )
