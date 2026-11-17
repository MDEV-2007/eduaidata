"""FastAPI application factory."""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import text

from eduintel.core.config import Settings, get_settings
from eduintel.core.db import Database
from eduintel.core.errors import register_error_handlers
from eduintel.core.logging import configure_logging, request_id_var
from eduintel.modules.analytics.router import router as analytics_router
from eduintel.modules.audit.router import router as audit_router
from eduintel.modules.data_sources.router import router as sources_router
from eduintel.modules.datasets.router import router as datasets_router
from eduintel.modules.identity.router import auth_router, users_router
from eduintel.modules.ingestion.queue import ArqJobQueue
from eduintel.modules.ingestion.router import router as ingestion_router
from eduintel.modules.ingestion.storage import build_object_store
from eduintel.modules.ml.router import router as ml_router
from eduintel.modules.organizations.router import router as organizations_router
from eduintel.modules.research.router import router as research_router
from eduintel.modules.warehouse import clickhouse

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
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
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
        if not hasattr(app.state, "object_store"):
            app.state.object_store = build_object_store(settings)
        queue = ArqJobQueue(settings.redis_url.get_secret_value())
        if not hasattr(app.state, "job_queue"):
            app.state.job_queue = queue
        try:
            yield
        finally:
            await queue.close()
            clickhouse_client = getattr(app.state, "clickhouse", None)
            if clickhouse_client is not None:
                await clickhouse_client.close()
            await app.state.db.dispose()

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
    app.include_router(api)
    return app
