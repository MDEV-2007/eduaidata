"""Audit log writer and reader. Writes join the caller's transaction (atomic with the action)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.logging import redact
from eduintel.modules.audit.models import AuditLog


class ActorType(StrEnum):
    USER = "user"
    SYSTEM = "system"
    ANONYMOUS = "anonymous"


class Outcome(StrEnum):
    SUCCESS = "success"
    DENIED = "denied"
    FAILURE = "failure"


@dataclass(frozen=True, slots=True)
class AuditContext:
    actor_type: ActorType
    actor_id: uuid.UUID | None
    ip_hash: str | None
    request_id: str | None


def record(
    session: AsyncSession,
    ctx: AuditContext,
    *,
    action: str,
    outcome: Outcome = Outcome.SUCCESS,
    organization_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditLog(
            actor_type=ctx.actor_type.value,
            actor_id=ctx.actor_id,
            organization_id=organization_id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id is not None else None,
            outcome=outcome.value,
            ip_hash=ctx.ip_hash,
            request_id=ctx.request_id,
            metadata_=redact(metadata or {}),
        )
    )


async def list_entries(
    session: AsyncSession,
    *,
    organization_ids: frozenset[uuid.UUID] | None,
    organization_id: uuid.UUID | None,
    before_id: int | None,
    limit: int,
) -> Sequence[AuditLog]:
    """Keyset-paginated, newest first.

    ``organization_ids=None`` means platform-wide access (includes platform-level entries).
    """
    stmt = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if organization_ids is not None:
        stmt = stmt.where(AuditLog.organization_id.in_(organization_ids))
    if organization_id is not None:
        stmt = stmt.where(AuditLog.organization_id == organization_id)
    if before_id is not None:
        stmt = stmt.where(AuditLog.id < before_id)
    return (await session.scalars(stmt)).all()


__all__ = ["ActorType", "AuditContext", "Outcome", "list_entries", "record"]
