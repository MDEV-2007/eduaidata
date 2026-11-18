"""Pull sync engine (docs/SYNC_ENGINE.md).

For each dataset of an eduexport source: fetch pages from the committed cursor, write
them as one JSONL batch, push the batch through the normal ingestion path (same contract
validation, privacy checks, bronze -> silver -> gold), and advance the cursor **only after
the import job succeeded**. A crash at any point leaves either the old cursor or a
pending job that is settled on the next run, so no batch is skipped and re-fetched
batches are de-duplicated (identical file checksum, natural-key upserts).
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.modules.audit.service import ActorType, AuditContext, Outcome, record
from eduintel.modules.data_sources import service as sources
from eduintel.modules.data_sources.models import (
    ContractStatus,
    DataContract,
    DataSource,
    LabelKind,
)
from eduintel.modules.ingestion.models import ImportJob, JobStatus
from eduintel.modules.ingestion.pipeline import PipelineDeps, process_import
from eduintel.modules.ingestion.service import UploadManifest, intake
from eduintel.modules.sync.client import EduExportClient, EduExportError
from eduintel.modules.sync.models import SyncState
from eduintel.modules.warehouse.erasure import erase_learners

logger = logging.getLogger(__name__)
SYSTEM = AuditContext(ActorType.SYSTEM, None, None, None)
RECORD_DATASETS = ("assessment_attempts", "question_responses")
_SUCCESS = (JobStatus.COMPLETED.value, JobStatus.PARTIALLY_COMPLETED.value)
_FAILED = (JobStatus.FAILED.value, JobStatus.CANCELLED.value)


class SyncError(RuntimeError):
    pass


@dataclass(slots=True)
class DatasetResult:
    dataset: str
    batches: int = 0
    records: int = 0
    jobs: list[str] = field(default_factory=list)
    error: str | None = None


async def _state(session: AsyncSession, source_id: uuid.UUID, dataset: str) -> SyncState:
    state = await session.scalar(
        select(SyncState).where(SyncState.source_id == source_id, SyncState.dataset == dataset)
    )
    if state is None:
        state = SyncState(source_id=source_id, dataset=dataset, records_synced=0)
        session.add(state)
        await session.flush()
    return state


async def _settle_pending(deps: PipelineDeps, state_id: uuid.UUID) -> str | None:
    """Finish a batch left by an interrupted run. Returns an error text if it failed."""
    async with deps.sessionmaker() as session:
        state = await session.get(SyncState, state_id)
        if state is None or state.pending_job_id is None:
            return None
        job_id = state.pending_job_id
    await process_import(deps, job_id)  # no-op if already finished or being processed
    async with deps.sessionmaker() as session:
        state = await session.get(SyncState, state_id)
        job = await session.get(ImportJob, job_id)
        if state is None:
            return None
        if job is not None and job.status in _SUCCESS:
            state.cursor = state.pending_cursor
            state.records_synced += job.accepted_rows or 0
            state.last_success_at = datetime.now(UTC)
            state.last_error = None
            error = None
        elif job is None or job.status in _FAILED:
            error = f"import job {job_id} {job.status if job else 'missing'}"
            state.last_error = error[:500]
        else:
            return f"import job {job_id} still {job.status}"
        state.pending_cursor = None
        state.pending_job_id = None
        await session.commit()
        return error


def _jsonl(records: list[dict[str, Any]]) -> bytes:
    return b"".join(
        json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode() + b"\n" for r in records
    )


async def _sync_labels(
    deps: PipelineDeps, client: EduExportClient, source: DataSource, page_size: int
) -> DatasetResult:
    result = DatasetResult("labels")
    cursor: str | None = None
    by_kind: dict[str, list[tuple[str, str]]] = {}
    while True:
        page = await client.page("labels", cursor=cursor, limit=page_size)
        _check_synthetic(page.is_synthetic, source)
        for item in page.records:
            by_kind.setdefault(item["kind"], []).append((str(item["key"]), str(item["label"])))
        result.records += len(page.records)
        cursor = page.next_cursor
        if not page.has_more:
            break
    async with deps.sessionmaker() as session:
        merged = await session.merge(source)
        for kind, items in by_kind.items():
            for start in range(0, len(items), sources.MAX_LABELS):
                await sources.upsert_labels(
                    session,
                    SYSTEM,
                    source=merged,
                    kind=LabelKind(kind),
                    items=items[start : start + sources.MAX_LABELS],
                )
    result.batches = 1
    return result


def _check_synthetic(is_synthetic: bool, source: DataSource) -> None:
    if is_synthetic != source.is_synthetic:
        raise SyncError("is_synthetic of the export does not match the data source")


async def _sync_records(
    deps: PipelineDeps,
    client: EduExportClient,
    source: DataSource,
    dataset: str,
    *,
    page_size: int,
    batch_records: int,
    max_batches: int | None,
) -> DatasetResult:
    result = DatasetResult(dataset)
    async with deps.sessionmaker() as session:
        state_id = (await _state(session, source.id, dataset)).id
        await session.commit()
    error = await _settle_pending(deps, state_id)
    if error and "still" in error:
        result.error = error
        return result

    while max_batches is None or result.batches < max_batches:
        async with deps.sessionmaker() as session:
            state = await session.get(SyncState, state_id)
            if state is None:
                raise SyncError("sync state disappeared")
            cursor = state.cursor
            state.last_run_at = datetime.now(UTC)
            await session.commit()

        records: list[dict[str, Any]] = []
        version = "1.0.0"
        has_more = False
        while len(records) < batch_records:
            page = await client.page(dataset, cursor=cursor, limit=page_size)
            _check_synthetic(page.is_synthetic, source)
            version = page.contract_version
            records.extend(page.records)
            has_more = page.has_more
            if page.records:
                cursor = page.next_cursor
            if not page.has_more:
                break
        if not records:
            break

        payload = _jsonl(records)
        manifest = UploadManifest(
            dataset=dataset,
            contract_version=version,
            record_count=len(records),
            sha256=hashlib.sha256(payload).hexdigest(),
            is_synthetic=source.is_synthetic,
        )
        async with deps.sessionmaker() as session:
            merged = await session.merge(source)
            intake_result = await intake(
                session,
                deps.settings,
                deps.store,
                None,  # processed inline below, not via the queue
                SYSTEM,
                source=merged,
                manifest=manifest,
                filename=f"{dataset}.jsonl",
                stream=io.BytesIO(payload),
                created_by=None,
            )
            state = await session.get(SyncState, state_id)
            if state is None:
                raise SyncError("sync state disappeared")
            state.pending_job_id = intake_result.job.id
            state.pending_cursor = cursor
            await session.commit()
        result.jobs.append(str(intake_result.job.id))
        error = await _settle_pending(deps, state_id)
        if error:
            result.error = error
            break
        result.batches += 1
        result.records += len(records)
        if not has_more:
            break
    return result


async def _sync_deletions(
    deps: PipelineDeps, client: EduExportClient, source: DataSource, page_size: int
) -> DatasetResult:
    """Erase learners the source reports as deleted; the cursor advances per erased page."""
    result = DatasetResult("deletions")
    async with deps.sessionmaker() as session:
        state = await _state(session, source.id, "deletions")
        state_id, cursor = state.id, state.cursor
        await session.commit()
    while True:
        page = await client.page("deletions", cursor=cursor, limit=page_size)
        _check_synthetic(page.is_synthetic, source)
        pseudonyms = [str(r["learner_pseudonym"]) for r in page.records]
        erased = await erase_learners(
            deps.clickhouse,
            organization_id=source.organization_id,
            source_id=source.id,
            pseudonyms=pseudonyms,
        )
        async with deps.sessionmaker() as session:
            current = await session.get(SyncState, state_id)
            if current is None:
                raise SyncError("sync state disappeared")
            state = current
            if page.records:
                cursor = page.next_cursor
                state.cursor = cursor
                state.records_synced += erased
            state.last_run_at = state.last_success_at = datetime.now(UTC)
            if erased:
                record(
                    session,
                    SYSTEM,
                    action="learners.erased",
                    organization_id=source.organization_id,
                    resource_type="data_source",
                    resource_id=source.id,
                    metadata={"count": erased, "synthetic": source.is_synthetic},
                )
            await session.commit()
        result.records += erased
        result.batches += 1 if page.records else 0
        if not page.has_more:
            return result


async def sync_source(
    deps: PipelineDeps,
    client: EduExportClient,
    source_id: uuid.UUID,
    *,
    page_size: int = 5000,
    batch_records: int = 50_000,
    max_batches: int | None = None,
) -> list[DatasetResult]:
    async with deps.sessionmaker() as session:
        source = await session.get(DataSource, source_id)
        if source is None or not source.is_active:
            raise SyncError("data source missing or inactive")
        if not source.is_synthetic and not deps.settings.eduexport_real_data_approved:
            raise SyncError(
                "refusing to pull real learner data: EI_EDUEXPORT_REAL_DATA_APPROVED is not set "
                "(requires the legal gate and explicit approval)"
            )
        # Nothing (not even labels) is pulled until every record dataset has an active
        # contract. A real source's contract cannot activate while legal_basis is pending.
        active = set(
            await session.scalars(
                select(DataContract.dataset).where(
                    DataContract.source_id == source.id,
                    DataContract.status == ContractStatus.ACTIVE.value,
                )
            )
        )
        missing = [d for d in RECORD_DATASETS if d not in active]
        if missing:
            raise SyncError(f"no active contract for {', '.join(missing)}; nothing pulled")
        session.expunge(source)

    results: list[DatasetResult] = []
    failed = False
    try:
        results.append(await _sync_labels(deps, client, source, page_size))
        for dataset in RECORD_DATASETS:
            outcome = await _sync_records(
                deps,
                client,
                source,
                dataset,
                page_size=page_size,
                batch_records=batch_records,
                max_batches=max_batches,
            )
            results.append(outcome)
            failed = failed or outcome.error is not None
        results.append(await _sync_deletions(deps, client, source, page_size))
    except (EduExportError, SyncError) as exc:
        failed = True
        results.append(DatasetResult("source", error=str(exc)[:500]))

    async with deps.sessionmaker() as session:
        stored = await session.get(DataSource, source_id)
        if stored is not None:
            now = datetime.now(UTC)
            if failed:
                stored.last_failed_sync_at = now
            else:
                stored.last_successful_sync_at = now
        record(
            session,
            SYSTEM,
            action="sync.completed" if not failed else "sync.failed",
            outcome=Outcome.FAILURE if failed else Outcome.SUCCESS,
            organization_id=source.organization_id,
            resource_type="data_source",
            resource_id=source_id,
            metadata={
                "datasets": {
                    r.dataset: {"records": r.records, "batches": r.batches} for r in results
                },
                "errors": [r.error for r in results if r.error],
                "synthetic": source.is_synthetic,
            },
        )
        await session.commit()
    return results
