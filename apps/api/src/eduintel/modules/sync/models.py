"""Pull-sync checkpoints (docs/SYNC_ENGINE.md)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from eduintel.core.db import Base, Timestamps, UUIDPrimaryKey


class SyncState(UUIDPrimaryKey, Timestamps, Base):
    """One row per (source, dataset). ``cursor`` only advances after the batch fetched from
    it has been imported successfully; until then it is held in ``pending_cursor``."""

    __tablename__ = "sync_states"
    __table_args__ = (UniqueConstraint("source_id", "dataset"),)

    source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dataset: Mapped[str] = mapped_column(String(60), nullable=False)
    cursor: Mapped[str | None] = mapped_column(Text)
    pending_cursor: Mapped[str | None] = mapped_column(Text)
    pending_job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_jobs.id", ondelete="SET NULL")
    )
    records_synced: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
