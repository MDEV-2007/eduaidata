"""EduAPI v1 — the external, key-authenticated API (docs/API.md).

Aggregate data only: there is no endpoint for individual learners, by design. Every
response comes from the organization's published (approved) gold version, applies the
stricter EduAPI threshold (>= 20 learners per cell) and rounds counts to the nearest 5.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from eduintel.api.deps import ObjectStoreDep, SessionDep, SettingsDep
from eduintel.core.errors import (
    AppError,
    NotFoundError,
    PermissionDeniedError,
    TooManyRequestsError,
)
from eduintel.modules.analytics.router import ClickHouseDep
from eduintel.modules.analytics.service import Analytics, Filters, Granularity, Scope
from eduintel.modules.api_keys import service
from eduintel.modules.api_keys.models import ApiKey
from eduintel.modules.datasets.service import published_version
from eduintel.modules.ml.models import ModelTask
from eduintel.modules.ml.service import PredictionInput, deployed_model, score
from eduintel.modules.warehouse.gold import GOLD_DATASET

logger = logging.getLogger(__name__)

API_MIN_LEARNERS = 20
PUBLIC_PREFIX = "/api/public/v1"
COUNT_KEYS = frozenset(
    {
        "attempts",
        "responses",
        "assessments",
        "processed_records",
        "cells",
        "suppressed",
        "score_distribution",
    }
)

ERRORS = {
    401: {"description": "Missing, invalid, expired or revoked API key (`invalid_api_key`)."},
    403: {"description": "The key lacks the scope this endpoint needs (`insufficient_scope`)."},
    422: {"description": "Invalid query parameters (`validation_error`)."},
    429: {
        "description": "Per-key rate limit exceeded (`rate_limited`). See `Retry-After`.",
        "headers": {"Retry-After": {"schema": {"type": "integer"}}},
    },
}

router = APIRouter(prefix=PUBLIC_PREFIX, tags=["EduAPI v1"], responses=ERRORS)  # type: ignore[arg-type]


def round5(value: Any) -> Any:
    return (
        int(5 * round(value / 5))
        if isinstance(value, int) and not isinstance(value, bool)
        else value
    )


def disclose(obj: Any, key: str | None = None) -> Any:
    """Round every count to the nearest 5 (statistical disclosure control)."""
    if isinstance(obj, dict):
        return {k: disclose(v, k) for k, v in obj.items()}
    if isinstance(obj, list):
        return [disclose(v, key) for v in obj]
    return round5(obj) if key in COUNT_KEYS else obj


@dataclass(frozen=True, slots=True)
class ApiClient:
    key: ApiKey


def _presented_key(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return request.headers.get("x-api-key")


async def api_client(request: Request, session: SessionDep) -> ApiClient:
    presented = _presented_key(request)
    if not presented:
        raise service.InvalidApiKeyError("API key required (Authorization: Bearer <key>)")
    key = await service.authenticate(session, presented)
    request.state.api_key_id = key.id
    decision = await request.app.state.rate_limiter.hit(key.id, key.rate_limit_per_minute)
    request.state.rate = decision
    if not decision.allowed:
        raise TooManyRequestsError("Rate limit exceeded", code="rate_limited")
    return ApiClient(key)


ClientDep = Annotated[ApiClient, Depends(api_client)]


def require(client: ApiClient, scope: str) -> None:
    if scope not in client.key.scopes:
        raise PermissionDeniedError(f"API key lacks scope {scope}", code="insufficient_scope")


async def usage_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Rate-limit headers and per-key usage accounting for every EduAPI request."""
    if not request.url.path.startswith(PUBLIC_PREFIX):
        return await call_next(request)
    started = time.perf_counter()
    response = await call_next(request)
    decision = getattr(request.state, "rate", None)
    if decision is not None:
        response.headers["X-RateLimit-Limit"] = str(decision.limit)
        response.headers["X-RateLimit-Remaining"] = str(decision.remaining)
        response.headers["X-RateLimit-Reset"] = str(decision.reset_seconds)
        if not decision.allowed:
            response.headers["Retry-After"] = str(decision.reset_seconds)
    key_id: uuid.UUID | None = getattr(request.state, "api_key_id", None)
    if key_id is not None:
        route = request.scope.get("route")
        endpoint = getattr(route, "path", request.url.path)[len(PUBLIC_PREFIX) :] or "/"
        try:
            async with request.app.state.db.sessionmaker() as session:
                await service.record_usage(
                    session,
                    key_id=key_id,
                    endpoint=endpoint[:80],
                    status_code=response.status_code,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
        except Exception:
            logger.warning("usage accounting failed", exc_info=True)
    return response


def get_filters(
    date_from: Annotated[date | None, Query(description="First month (YYYY-MM-DD).")] = None,
    date_to: Annotated[date | None, Query(description="Last month (YYYY-MM-DD).")] = None,
    subject_id: uuid.UUID | None = None,
    grade: Annotated[int | None, Query(ge=0, le=12)] = None,
    assessment_type: Annotated[str | None, Query(max_length=20)] = None,
    topic_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    return {
        "date_from": date_from,
        "date_to": date_to,
        "subject_id": subject_id,
        "grade": grade,
        "assessment_type": assessment_type,
        "topic_id": topic_id,
    }


FiltersDep = Annotated[dict[str, Any], Depends(get_filters)]


async def _engine(
    client: ApiClient, session: Any, clickhouse: Any, settings: Any, filters: dict[str, Any]
) -> Analytics:
    require(client, "analytics:read")
    version = await published_version(
        session,
        organization_id=client.key.organization_id,
        name=GOLD_DATASET,
        is_synthetic=client.key.is_synthetic,
    )
    if version is None:
        raise NotFoundError("No published analytics yet", code="no_published_version")
    f = Filters(
        organization_id=client.key.organization_id, synthetic=client.key.is_synthetic, **filters
    )
    scope = Scope(f, version, settings.gold_min_cell_size, min_learners=API_MIN_LEARNERS)
    return Analytics(session, clickhouse, scope)


def _public(envelope: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = disclose(envelope)
    body.pop("dataset_version_id", None)
    body["disclosure_control"] = {
        "min_learners_per_cell": API_MIN_LEARNERS,
        "counts_rounded_to": 5,
    }
    return body


@router.get(
    "/overview",
    summary="Headline indicators",
    description="Attempts, average and approximate median score (0-100), completion rate, "
    "subjects and topics covered, data quality and freshness. Scope: `analytics:read`.",
)
async def overview(
    client: ClientDep,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    filters: FiltersDep,
) -> dict[str, Any]:
    engine = await _engine(client, session, clickhouse, settings, filters)
    return _public(await engine.overview())


@router.get(
    "/trends",
    summary="Monthly / quarterly / yearly trend",
    description="Needs 3+ periods. Scope: `analytics:read`.",
)
async def trends(
    client: ClientDep,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    filters: FiltersDep,
    granularity: Granularity = "month",
) -> dict[str, Any]:
    engine = await _engine(client, session, clickhouse, settings, filters)
    return _public(await engine.trends(granularity))


@router.get("/subjects", summary="Subject analytics", description="Scope: `analytics:read`.")
async def subjects(
    client: ClientDep,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    filters: FiltersDep,
) -> dict[str, Any]:
    engine = await _engine(client, session, clickhouse, settings, filters)
    return _public(await engine.subjects())


@router.get(
    "/topics",
    summary="Topic analytics",
    description="Strong/weak topics and common mistakes. Scope: `analytics:read`.",
)
async def topics(
    client: ClientDep,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    filters: FiltersDep,
) -> dict[str, Any]:
    engine = await _engine(client, session, clickhouse, settings, filters)
    return _public(await engine.topics())


@router.get(
    "/questions",
    summary="Question analytics",
    description="Correct rates, discrimination, IRT difficulty. Scope: `analytics:read`.",
)
async def questions(
    client: ClientDep,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    filters: FiltersDep,
    order: Literal["hardest", "easiest", "discrimination"] = "hardest",
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, Any]:
    engine = await _engine(client, session, clickhouse, settings, filters)
    return _public(await engine.questions(limit=limit, order=order))


@router.get("/assessments", summary="Assessment analytics", description="Scope: `analytics:read`.")
async def assessments(
    client: ClientDep,
    session: SessionDep,
    clickhouse: ClickHouseDep,
    settings: SettingsDep,
    filters: FiltersDep,
) -> dict[str, Any]:
    engine = await _engine(client, session, clickhouse, settings, filters)
    return _public(await engine.assessments())


@router.get("/datasets", summary="Approved dataset metadata", description="Scope: `datasets:read`.")
async def datasets(client: ClientDep, session: SessionDep) -> dict[str, Any]:
    require(client, "datasets:read")
    version = await published_version(
        session,
        organization_id=client.key.organization_id,
        name=GOLD_DATASET,
        is_synthetic=client.key.is_synthetic,
    )
    return {
        "dataset": GOLD_DATASET,
        "synthetic": client.key.is_synthetic,
        "published_version": (
            {
                "version": version.version,
                "approved_at": version.reviewed_at.isoformat() if version.reviewed_at else None,
                "quality_score": float(version.quality_score),
                "schema_version": "1.0.0",
            }
            if version
            else None
        ),
    }


class PredictionBody(BaseModel):
    subject_id: uuid.UUID
    grade_level: int = Field(ge=0, le=12)
    assessment_type: str = Field(max_length=20)
    prior_attempts: int = Field(ge=1, le=10_000)
    prior_mean_score: float = Field(ge=0, le=100)
    last_score: float = Field(ge=0, le=100)
    days_since_last: int = Field(ge=0, le=3650)
    prior_completion_rate: float = Field(ge=0, le=1)


@router.post(
    "/models/performance/predict",
    summary="Score a hypothetical learner profile",
    description="Uses the organization's deployed performance model. Takes a profile, not a "
    "learner; there is no learner lookup. For planning only, never for decisions about an "
    "individual. Scope: `models:predict`.",
)
async def predict(
    body: PredictionBody, client: ClientDep, session: SessionDep, store: ObjectStoreDep
) -> dict[str, Any]:
    require(client, "models:predict")
    model = await deployed_model(
        session,
        organization_id=client.key.organization_id,
        is_synthetic=client.key.is_synthetic,
        task=ModelTask.PERFORMANCE_PREDICTION,
    )
    if model is None:
        raise AppError("No deployed performance model", code="no_deployed_model")
    result = await score(store, model, PredictionInput(**body.model_dump()))
    result.pop("model_version_id", None)
    return result
