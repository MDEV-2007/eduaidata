from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from eduintel.core.db import Base, UUIDPrimaryKey


class Layer(StrEnum):
    SILVER = "silver"
    GOLD = "gold"


class PrivacyStatus(StrEnum):
    RESTRICTED = "restricted"  # silver: row-level, never published
    PENDING_REVIEW = "pending_review"  # gold awaiting promotion approval
    APPROVED = "approved"
    REJECTED = "rejected"
    STALE = "stale"  # lineage affected by deletion, must be recomputed


class Dataset(UUIDPrimaryKey, Base):
    __tablename__ = "datasets"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", "layer", "is_synthetic"),
        CheckConstraint("layer IN ('silver', 'gold')", name="layer_known"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    layer: Mapped[str] = mapped_column(String(10), nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DatasetVersion(UUIDPrimaryKey, Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version"),
        CheckConstraint(
            "privacy_status IN ('restricted', 'pending_review', 'approved', 'rejected', 'stale')",
            name="privacy_status_known",
        ),
        CheckConstraint("quality_score BETWEEN 0 AND 100", name="quality_range"),
        Index(
            "uq_dataset_versions_current",
            "dataset_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False)
    row_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quality_score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    privacy_status: Mapped[str] = mapped_column(String(20), nullable=False)
    retention_policy: Mapped[str] = mapped_column(String(40), nullable=False)
    lineage: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
