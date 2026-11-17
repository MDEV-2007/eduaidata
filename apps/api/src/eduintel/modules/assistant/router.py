from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from eduintel.api.deps import PrincipalDep, SessionDep, SettingsDep, UserContextDep
from eduintel.modules.analytics.router import ClickHouseDep, get_filters
from eduintel.modules.assistant import service

router = APIRouter(prefix="/assistant", tags=["assistant"])


class Ask(BaseModel):
    organization_id: uuid.UUID
    question: Annotated[str, Field(min_length=3, max_length=500)]
    synthetic: bool = False
    subject_id: uuid.UUID | None = None
    topic_id: uuid.UUID | None = None
    grade: Annotated[int | None, Field(ge=0, le=12)] = None


@router.get("/capabilities")
async def capabilities(_: PrincipalDep) -> list[dict[str, Any]]:
    return service.capabilities()


@router.post("/ask")
async def ask(
    body: Ask,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
    settings: SettingsDep,
    clickhouse: ClickHouseDep,
) -> dict[str, Any]:
    filters = get_filters(
        organization_id=body.organization_id,
        synthetic=body.synthetic,
        subject_id=body.subject_id,
        topic_id=body.topic_id,
        grade=body.grade,
    )
    return await service.ask(
        session=session,
        clickhouse=clickhouse,
        principal=principal,
        ctx=ctx,
        filters=filters,
        question=body.question,
        k=settings.gold_min_cell_size,
    )
