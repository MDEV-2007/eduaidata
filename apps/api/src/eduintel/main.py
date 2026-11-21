"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text

from eduintel.core.config import Settings, get_settings
from eduintel.core.db import Database
from eduintel.core.errors import register_error_handlers
from eduintel.core.logging import configure_logging, request_id_var
from eduintel.core.observability import HTTP_LATENCY, HTTP_REQUESTS, init_sentry
from eduintel.modules.analytics.router import router as analytics_router
from eduintel.modules.api_keys.public import router as public_router
from eduintel.modules.api_keys.public import usage_middleware
from eduintel.modules.api_keys.ratelimit import RedisRateLimiter
from eduintel.modules.api_keys.router import router as api_keys_router
from eduintel.modules.api_keys.service import UsageBuffer
from eduintel.modules.assistant.router import router as assistant_router
from eduintel.modules.audit.router import router as audit_router
from eduintel.modules.data_sources.router import router as sources_router
from eduintel.modules.datasets.router import router as datasets_router
from eduintel.modules.desktop.router import router as desktop_router
from eduintel.modules.identity.router import auth_router, users_router
from eduintel.modules.ingestion.queue import ArqJobQueue
from eduintel.modules.ingestion.router import router as ingestion_router
from eduintel.modules.ingestion.storage import build_object_store
from eduintel.modules.ml.router import router as ml_router
from eduintel.modules.operations.router import router as operations_router
from eduintel.modules.organizations.router import router as organizations_router
from eduintel.modules.research.router import router as research_router
from eduintel.modules.semantic.router import router as semantic_router
from eduintel.modules.warehouse import clickhouse
from eduintel.ops import gauge_loop

logger = logging.getLogger("eduintel.http")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")


async def request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
    request.state.request_id = request_id
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
    finally:
        request_id_var.reset(token)
    elapsed = time.perf_counter() - started
    elapsed_ms = round(elapsed * 1000, 1)
    route = request.scope.get("route")
    template = getattr(route, "path", None) or "unmatched"
    HTTP_REQUESTS.labels(request.method, template, str(response.status_code)).inc()
    HTTP_LATENCY.labels(request.method, template).observe(elapsed)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    logger.info(
        "request",
        extra={
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": elapsed_ms,
            "request_id": request_id,
        },
    )
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.db = Database(settings.database_url.get_secret_value())
        app.state.usage_buffer = getattr(app.state, "usage_buffer", UsageBuffer())
        flusher = asyncio.create_task(_flush_usage(app))
        gauges = (
            asyncio.create_task(gauge_loop(app.state.db.sessionmaker))
            if settings.metrics_enabled
            else None
        )
        if not hasattr(app.state, "object_store"):
            app.state.object_store = build_object_store(settings)
        queue = ArqJobQueue(settings.redis_url.get_secret_value())
        if not hasattr(app.state, "job_queue"):
            app.state.job_queue = queue
        limiter = RedisRateLimiter(settings.redis_url.get_secret_value())
        if not hasattr(app.state, "rate_limiter"):
            app.state.rate_limiter = limiter
        try:
            yield
        finally:
            await _shutdown(app, [flusher, gauges], queue, limiter)

    app = FastAPI(
        title="EduIntelligence API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
    )
    app.state.settings = settings
    register_error_handlers(app)

    _register_observability(app, settings)

    app.middleware("http")(usage_middleware)
    app.middleware("http")(request_context)

    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    async def ready(request: Request) -> JSONResponse:
        checks: dict[str, bool] = {}
        try:
            async with request.app.state.db.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            checks["postgres"] = True
        except Exception:
            logger.warning("postgres readiness failed", exc_info=True)
            checks["postgres"] = False
        checks["clickhouse"] = await run_in_threadpool(clickhouse.ping, settings)
        ok = all(checks.values())
        return JSONResponse(
            {"status": "ok" if ok else "degraded", "checks": checks}, 200 if ok else 503
        )

    _register_routes(app)
    _public_docs(app)
    return app


def _register_observability(app: FastAPI, settings: Settings) -> None:
    init_sentry(settings, "api")
    if settings.metrics_enabled:

        @app.get("/metrics", include_in_schema=False)
        async def metrics() -> Response:
            # Internal only: nginx does not route /metrics; Prometheus scrapes api:8000.
            return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


async def _shutdown(
    app: FastAPI, tasks: list[asyncio.Task[Any] | None], queue: Any, limiter: Any
) -> None:
    """Stop background tasks and close every client; each step runs even if an earlier one
    fails, so nothing is left open."""
    for task in tasks:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
    steps: list[tuple[str, Callable[[], Awaitable[Any]]]] = [
        ("usage flush", lambda: app.state.usage_buffer.flush(app.state.db.sessionmaker)),
        ("job queue", queue.close),
        ("rate limiter", limiter.close),
    ]
    clickhouse_client = getattr(app.state, "clickhouse", None)
    if clickhouse_client is not None:
        steps.append(("clickhouse", clickhouse_client.close))
    steps.append(("database", app.state.db.dispose))
    for name, step in steps:
        try:
            await step()
        except Exception:
            logger.exception("shutdown: %s failed", name)


async def _flush_usage(app: FastAPI) -> None:
    while True:
        await asyncio.sleep(10)
        try:
            await app.state.usage_buffer.flush(app.state.db.sessionmaker)
        except Exception:
            logger.warning("usage flush failed", exc_info=True)


def _register_routes(app: FastAPI) -> None:
    api = APIRouter(prefix="/api/v1")
    api.include_router(auth_router)
    api.include_router(users_router)
    api.include_router(organizations_router)
    api.include_router(audit_router)
    api.include_router(sources_router)
    api.include_router(ingestion_router)
    api.include_router(datasets_router)
    api.include_router(analytics_router)
    api.include_router(ml_router)
    api.include_router(research_router)
    api.include_router(api_keys_router)
    api.include_router(semantic_router)
    api.include_router(assistant_router)
    api.include_router(operations_router)
    api.include_router(desktop_router)
    app.include_router(api)
    app.include_router(public_router)


def _public_docs(app: FastAPI) -> None:
    """Separate, always-available OpenAPI document for the external EduAPI."""
    schema_cache: dict[str, Any] = {}

    def public_schema() -> dict[str, Any]:
        if not schema_cache:
            schema = get_openapi(
                title="EduAPI",
                version="1.0.0",
                description=PUBLIC_API_DESCRIPTION,
                routes=public_router.routes,
            )
            schema.setdefault("components", {})["securitySchemes"] = {
                "ApiKey": {
                    "type": "http",
                    "scheme": "bearer",
                    "description": "ei_live_… or ei_syn_…",
                }
            }
            schema["security"] = [{"ApiKey": []}]
            schema_cache.update(schema)
        return schema_cache

    @app.get("/api/public/openapi.json", include_in_schema=False)
    async def public_openapi() -> JSONResponse:
        return JSONResponse(public_schema())

    @app.get("/api/public/docs", include_in_schema=False)
    async def public_swagger() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="/api/public/openapi.json", title="EduAPI v1")


PUBLIC_API_DESCRIPTION = """
Aggregated education statistics for organizations that hold an EduIntelligence API key.

**Authentication.** `Authorization: Bearer <key>` (or `X-API-Key`). Keys are bound to one
organization and to either real (`ei_live_…`) or synthetic (`ei_syn_…`) data, carry scopes
(`analytics:read`, `datasets:read`, `models:predict`) and expire.

**Privacy.** Only approved, published aggregates. Cells describing fewer than 20 learners
are excluded and every count is rounded to the nearest 5. There is no endpoint for
individual learners.

**Rate limits.** Per key, per minute. Every response carries `X-RateLimit-Limit`,
`X-RateLimit-Remaining` and `X-RateLimit-Reset`; exceeding the limit returns `429` with
`Retry-After`.

**Errors.** `{"error": {"code", "message", "request_id"}}` — codes include
`invalid_api_key` (401), `insufficient_scope` (403), `no_published_version` (404),
`validation_error` (422), `rate_limited` (429).

**Versioning.** The version is in the path (`/api/public/v1`). Breaking changes ship as a
new version; v1 stays available for at least 6 months after its successor.
"""
