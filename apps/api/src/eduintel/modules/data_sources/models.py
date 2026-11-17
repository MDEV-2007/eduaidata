from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from eduintel.core.db import Base, Timestamps, UUIDPrimaryKey


class SourceType(StrEnum):
    PLATFORM = "platform"
    INSTITUTION = "institution"
    PUBLIC_DATASET = "public_dataset"
    SYNTHETIC = "synthetic"


class IntegrationMethod(StrEnum):
    FILE_UPLOAD = "file_upload"
    API_PUSH = "api_push"
    API_PULL = "api_pull"


class QualityStatus(StrEnum):
    UNKNOWN = "unknown"
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    FAILING = "failing"


class ContractStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    RETIRED = "retired"


def _values(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{e.value}'" for e in enum)


class DataSource(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        UniqueConstraint("organization_id", "slug"),
        CheckConstraint(f"source_type IN ({_values(SourceType)})", name="source_type_known"),
        CheckConstraint(
            f"integration_method IN ({_values(IntegrationMethod)})", name="method_known"
        ),
        CheckConstraint(f"data_quality_status IN ({_values(QualityStatus)})", name="quality_known"),
        # A synthetic source can never be flagged as real and vice versa.
        CheckConstraint("(source_type = 'synthetic') = is_synthetic", name="synthetic_consistent"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(63), nullable=False)
    source_type: Mapped[str] = mapped_column(String(30), nullable=False)
    integration_method: Mapped[str] = mapped_column(String(30), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    retention_policy: Mapped[str] = mapped_column(String(40), nullable=False)
    data_quality_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=QualityStatus.UNKNOWN.value
    )
    last_successful_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_failed_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class DataContract(UUIDPrimaryKey, Base):
    __tablename__ = "data_contracts"
    __table_args__ = (
        UniqueConstraint("source_id", "dataset", "version"),
        CheckConstraint(f"status IN ({_values(ContractStatus)})", name="status_known"),
        Index("ix_data_contracts_source_dataset_status", "source_id", "dataset", "status"),
    )

    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    dataset: Mapped[str] = mapped_column(String(60), nullable=False)
    version: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ContractStatus.DRAFT.value
    )
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    spec_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class LabelKind(StrEnum):
    SUBJECT = "subject"
    TOPIC = "topic"
    ASSESSMENT = "assessment"
    QUESTION = "question"


class DimensionLabel(Base):
    """Human-readable names for canonical IDs (uuid5 of a source key). Public (P0) data:
    subject, topic, assessment and question titles. Never learner data."""

    __tablename__ = "dimension_labels"
    __table_args__ = (CheckConstraint(f"kind IN ({_values(LabelKind)})", name="kind_known"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
