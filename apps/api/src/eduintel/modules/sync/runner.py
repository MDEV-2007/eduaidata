"""Wiring for the configured eduexport source (worker cron and CLI)."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Any

from eduintel.core.config import Settings
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.client import EduExportClient
from eduintel.modules.sync.engine import Progress, SyncError, sync_source


def client_from(settings: Settings) -> EduExportClient:
    if not settings.eduexport_enabled or settings.eduexport_secret is None:
        raise SyncError("eduexport is not configured (EI_EDUEXPORT_*)")
    return EduExportClient(
        settings.eduexport_url or "",
        settings.eduexport_key_id or "",
        settings.eduexport_secret.get_secret_value(),
    )


async def run_configured(
    deps: PipelineDeps, progress: Progress | None = None
) -> list[dict[str, Any]]:
    settings = deps.settings
    client = client_from(settings)
    try:
        results = await sync_source(
            deps,
            client,
            uuid.UUID(settings.eduexport_source_id or ""),
            page_size=settings.eduexport_page_size,
            batch_records=settings.eduexport_batch_records,
            progress=progress,
        )
    finally:
        await client.aclose()
    return [asdict(r) for r in results]
