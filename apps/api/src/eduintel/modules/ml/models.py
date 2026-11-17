"""Model registry (docs/ML_STRATEGY.md). Holds what ai.md section 9.4 requires per model:
name, version, training dataset version, parameters, evaluation, artifact, approval and
deployment status. MLflow is deferred (ADR-0007); this registry is the source of truth."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from eduintel.core.db import Base


class ModelTask(StrEnum):
    PERFORMANCE_PREDICTION = "performance_prediction"
    QUESTION_CALIBRATION = "question_calibration"


class TrainingStatus(StrEnum):
    QUEUED = "queued"
    TRAINING = "training"
    TRAINED = "trained"
    INSUFFICIENT_DATA = "insufficient_data"
    FAILED = "failed"


class ApprovalStatus(StrEnum):
    NOT_REVIEWABLE = "not_reviewable"  # not trained successfully
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"


class DeploymentStatus(StrEnum):
    NOT_DEPLOYED = "not_deployed"
    DEPLOYED = "deployed"
    RETIRED = "retired"


def _values(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{e.value}'" for e in enum)


class ModelVersion(Base):
    __tablename__ = "ml_model_versions"
    __table_args__ = (
        UniqueConstraint("organization_id", "is_synthetic", "task", "version"),
        CheckConstraint(f"task IN ({_values(ModelTask)})", name="task_known"),
        CheckConstraint(f"training_status IN ({_values(TrainingStatus)})", name="training_known"),
        CheckConstraint(f"approval_status IN ({_values(ApprovalStatus)})", name="approval_known"),
        CheckConstraint(
            f"deployment_status IN ({_values(DeploymentStatus)})", name="deployment_known"
        ),
        CheckConstraint(
            "deployment_status <> 'deployed' OR approval_status = 'approved'",
            name="deploy_requires_approval",
        ),
        # At most one deployed version per task, tenant and data kind.
        Index(
            "uq_ml_model_versions_deployed",
            "organization_id",
            "is_synthetic",
            "task",
            unique=True,
            postgresql_where=text("deployment_status = 'deployed'"),
        ),
        Index("ix_ml_model_versions_org_created", "organization_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)
    task: Mapped[str] = mapped_column(String(40), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    algorithm: Mapped[str | None] = mapped_column(String(60))
    training_status: Mapped[str] = mapped_column(String(20), nullable=False)
    approval_status: Mapped[str] = mapped_column(String(20), nullable=False)
    deployment_status: Mapped[str] = mapped_column(String(20), nullable=False)
    training_dataset_version_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    evaluation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    artifact_key: Mapped[str | None] = mapped_column(String(300))
    artifact_sha256: Mapped[str | None] = mapped_column(String(64))
    code_version: Mapped[str] = mapped_column(String(64), nullable=False)
    error_message: Mapped[str | None] = mapped_column(String(500))
    trained_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deployed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ItemCalibration(Base):
    """Rasch item parameters of a calibration model version. Items only, never persons."""

    __tablename__ = "ml_item_calibrations"

    model_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ml_model_versions.id", ondelete="CASCADE"), primary_key=True
    )
    question_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    subject_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    difficulty: Mapped[float] = mapped_column(Float, nullable=False)
    standard_error: Mapped[float] = mapped_column(Float, nullable=False)
    infit: Mapped[float] = mapped_column(Float, nullable=False)
    outfit: Mapped[float] = mapped_column(Float, nullable=False)
    responses: Mapped[int] = mapped_column(Integer, nullable=False)
