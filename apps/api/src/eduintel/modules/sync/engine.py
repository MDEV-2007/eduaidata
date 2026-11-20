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
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.errors import AppError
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
from eduintel.modules.sync.client import EduExportClient, EduExportError, Manifest
from eduintel.modules.sync.models import SyncState
from eduintel.modules.warehouse.erasure import erase_learners, invalidate_records

logger = logging.getLogger(__name__)
SYSTEM = AuditContext(ActorType.SYSTEM, None, None, None)
RECORD_DATASETS = ("assessment_attempts", "question_responses")
SUPPORTED_CONTRACT_MAJOR = 1
# Identity of a record within one export (duplicates in a batch keep the last occurrence).
RECORD_KEYS: dict[str, tuple[str, ...]] = {
    "assessment_attempts": ("attempt_key",),
    "question_responses": ("attempt_key", "question_key"),
}
_SUCCESS = (JobStatus.COMPLETED.value, JobStatus.PARTIALLY_COMPLETED.value)
_FAILED = (JobStatus.FAILED.value, JobStatus.CANCELLED.value)


class SyncError(RuntimeError):
    pass


# Progress reporter: (event, details). Receives step names and counts only, never records.
Progress = Callable[[str, dict[str, Any]], Awaitable[None]]


async def _report(progress: Progress | None, event: str, details: dict[str, Any]) -> None:
    """Report progress; a failing reporter never affects the sync itself."""
    if progress is None:
        return
    try:
        await progress(event, details)
    except Exception:
        logger.warning("sync progress report failed", exc_info=True)


@dataclass(slots=True)
class DatasetResult:
    dataset: str
    batches: int = 0
    records: int = 0
    jobs: list[str] = field(default_factory=list)
    error: str | None = None
    complete: bool = False  # reached the end of the source's data in this run
    received: int = 0  # records delivered by the source
    duplicates: int = 0  # same record identity more than once in a batch (last one kept)
    rejected: int = 0  # records of a batch the import refused (nothing of it was loaded)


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


async def _step(
    progress: Progress | None, name: str, work: Awaitable[DatasetResult]
) -> DatasetResult:
    await _report(progress, "sync.step.started", {"step": name})
    try:
        outcome = await work
    except Exception as exc:
        await _report(progress, "sync.step.failed", {"step": name, "error": str(exc)[:300]})
        raise
    await _report(
        progress,
        "sync.step.finished",
        {
            "step": name,
            "records": outcome.records,
            "batches": outcome.batches,
            "complete": outcome.complete,
            "error": outcome.error,
            "received": outcome.received,
            "duplicates": outcome.duplicates,
            "rejected": outcome.rejected,
        },
    )
    return outcome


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


def _assert_allowed(deps: PipelineDeps, source: DataSource) -> None:
    """The real-data gate, re-checked before every export request and every commit."""
    if not source.is_synthetic and not deps.settings.eduexport_real_data_approved:
        raise SyncError(
            "refusing to pull real learner data: EI_EDUEXPORT_REAL_DATA_APPROVED is not set "
            "(requires the legal gate and explicit approval)"
        )


def _check_manifest(manifest: Manifest, source: DataSource) -> None:
    """Fail closed unless the source serves a compatible contract for every record dataset."""
    if manifest.is_synthetic != source.is_synthetic:
        raise SyncError("is_synthetic of the export manifest does not match the data source")
    # Minor versions are additive; the change feed applies its own minimum (MIN_FEED_VERSION).
    if _version(manifest.contract_version)[:1] != (SUPPORTED_CONTRACT_MAJOR,):
        raise SyncError(
            f"eduexport contract {manifest.contract_version} is not supported "
            f"(need {SUPPORTED_CONTRACT_MAJOR}.x)"
        )
    for dataset in (*RECORD_DATASETS, "labels", "deletions"):
        if dataset not in manifest.datasets:
            raise SyncError(f"eduexport manifest does not offer {dataset}")


def _dedupe(dataset: str, records: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    keys = RECORD_KEYS.get(dataset)
    if keys is None:
        return records, 0
    latest: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in records:
        latest[tuple(row.get(k) for k in keys)] = row  # dict keeps first-seen order
    return list(latest.values()), len(records) - len(latest)


def _check_synthetic(is_synthetic: bool, source: DataSource) -> None:
    if is_synthetic != source.is_synthetic:
        raise SyncError("is_synthetic of the export does not match the data source")


async def _sync_records(  # noqa: PLR0915  (one linear, checkpointed loop)
    deps: PipelineDeps,
    client: EduExportClient,
    source: DataSource,
    dataset: str,
    *,
    page_size: int,
    batch_records: int,
    max_batches: int | None,
    mode: str | None = None,
    extra: dict[str, Any] | None = None,
    progress: Progress | None = None,
) -> DatasetResult:
    """Pull one dataset. ``mode="changes"`` follows the change feed (own cursor state);
    ``extra`` adds fields to every record (snapshot rows get source_revision = head)."""
    state_name = f"{dataset}:changes" if mode == "changes" else dataset
    result = DatasetResult(state_name)
    async with deps.sessionmaker() as session:
        state_id = (await _state(session, source.id, state_name)).id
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

        committed = cursor
        records: list[dict[str, Any]] = []
        version = "1.0.0"
        has_more = False
        while len(records) < batch_records:
            page = await client.page(dataset, cursor=cursor, limit=page_size, mode=mode)
            _check_synthetic(page.is_synthetic, source)
            version = page.contract_version
            records.extend({**(extra or {}), **r} for r in page.records)
            result.received += len(page.records)
            has_more = page.has_more
            # A change-feed page can be empty yet advance (all touched attempts ineligible).
            if page.records or mode == "changes":
                cursor = page.next_cursor
            if not page.has_more:
                break
        if not records:
            if cursor != committed:
                await _commit_cursor(deps, state_id, cursor)
            if has_more:
                continue
            result.complete = True
            break

        records, duplicates = _dedupe(dataset, records)
        result.duplicates += duplicates
        _assert_allowed(deps, source)  # never commit real data once the gate is closed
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
            result.rejected += len(records)
            break
        result.batches += 1
        result.records += len(records)
        await _report(
            progress,
            "sync.batch",
            {"step": state_name, "batches": result.batches, "records": result.records},
        )
        if not has_more:
            result.complete = True
            break
    return result


async def _commit_cursor(deps: PipelineDeps, state_id: uuid.UUID, cursor: str | None) -> None:
    async with deps.sessionmaker() as session:
        state = await session.get(SyncState, state_id)
        if state is None:
            raise SyncError("sync state disappeared")
        state.cursor = cursor
        state.last_success_at = datetime.now(UTC)
        await session.commit()


async def _sync_invalidations(
    deps: PipelineDeps, client: EduExportClient, source: DataSource, page_size: int
) -> DatasetResult:
    """Remove records the source says are no longer valid (flagged, deleted, ineligible)."""
    result = DatasetResult("invalidations")
    async with deps.sessionmaker() as session:
        state = await _state(session, source.id, "invalidations")
        state_id, cursor = state.id, state.cursor
        await session.commit()
    while True:
        page = await client.page("invalidations", cursor=cursor, limit=page_size)
        _check_synthetic(page.is_synthetic, source)
        attempts = [
            uuid.uuid5(source.id, str(r["attempt_key"]))
            for r in page.records
            if not r.get("question_key")
        ]
        answers = [
            (
                uuid.uuid5(source.id, str(r["attempt_key"])),
                uuid.uuid5(source.id, str(r["question_key"])),
            )
            for r in page.records
            if r.get("question_key")
        ]
        await invalidate_records(
            deps.clickhouse,
            organization_id=source.organization_id,
            source_id=source.id,
            attempt_ids=attempts,
            answers=answers,
        )
        cursor = page.next_cursor
        async with deps.sessionmaker() as session:
            current = await session.get(SyncState, state_id)
            if current is None:
                raise SyncError("sync state disappeared")
            current.cursor = cursor
            current.records_synced += len(page.records)
            current.last_run_at = current.last_success_at = datetime.now(UTC)
            if page.records:
                reasons: dict[str, int] = {}
                for r in page.records:
                    reasons[str(r["reason"])] = reasons.get(str(r["reason"]), 0) + 1
                record(
                    session,
                    SYSTEM,
                    action="records.invalidated",
                    organization_id=source.organization_id,
                    resource_type="data_source",
                    resource_id=source.id,
                    metadata={"count": len(page.records), "reasons": reasons},
                )
            await session.commit()
        result.records += len(page.records)
        result.batches += 1 if page.records else 0
        if not page.has_more:
            result.complete = True
            return result


FEED_STATE = "_change_feed"
# eduexport < 1.4.0 ordered its change feed by sequence id only, which skips a change
# whose transaction commits after a later one (integration audit H1). Such a feed is
# refused; 1.4.0 follows finished transactions only.
MIN_FEED_VERSION = (1, 4, 0)


def _version(text: str) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in text.split("."))
    except ValueError:
        return (0,)


async def _feed(
    deps: PipelineDeps, client: EduExportClient, source: DataSource
) -> dict[str, Any] | None:
    """Change-feed bookkeeping {head, head_cursor, snapshot_done}; ``None`` when the source
    has no change feed (eduexport before v1.2.0), which keeps the legacy cursors. Cursors
    are opaque; from contract 1.4.0 they follow finished source transactions."""
    async with deps.sessionmaker() as session:
        state = await _state(session, source.id, FEED_STATE)
        await session.commit()
        if state.cursor:
            stored: dict[str, Any] = json.loads(state.cursor)
            if _version(str(stored.get("contract", "0"))) < MIN_FEED_VERSION:
                raise SyncError(
                    "change-feed state was built from eduexport < 1.4.0 (sequence-ordered "
                    "cursors that can skip late commits); reset this source's sync state"
                )
            return stored
    try:
        page = await client.page("change_head")
    except EduExportError:
        return None
    if not page.records:
        return None
    if _version(page.contract_version) < MIN_FEED_VERSION:
        raise SyncError(
            f"eduexport {page.contract_version} change feed can skip late-committing "
            "changes; upgrade the source to contract 1.4.0 or later"
        )
    feed: dict[str, Any] = {
        "head": int(page.records[0]["source_revision"]),
        "head_cursor": page.next_cursor,
        "snapshot_done": False,
        "contract": page.contract_version,
    }
    await _restart_snapshot(deps, source)
    await _save_feed(deps, source, feed)
    return feed


async def _restart_snapshot(deps: PipelineDeps, source: DataSource) -> None:
    """A new change feed starts at the head, so every change made before it - including
    corrections to records an earlier sync without a feed already imported - must come
    from the snapshot. Rewind the snapshot cursors so it re-reads every record; rows are
    stamped with the head revision and replace the older imports in silver."""
    async with deps.sessionmaker() as session:
        for name in RECORD_DATASETS:
            state = await _state(session, source.id, name)
            if state.pending_job_id is not None:
                raise SyncError(f"{name}: an import is still pending; retry the sync later")
            state.cursor = None
        await session.commit()


async def _save_feed(deps: PipelineDeps, source: DataSource, feed: dict[str, Any]) -> None:
    async with deps.sessionmaker() as session:
        state = await _state(session, source.id, FEED_STATE)
        state.cursor = json.dumps(feed)
        await session.commit()


async def _start_change_cursors(deps: PipelineDeps, source: DataSource, cursor: str) -> None:
    async with deps.sessionmaker() as session:
        for name in (*(f"{d}:changes" for d in RECORD_DATASETS), "invalidations"):
            state = await _state(session, source.id, name)
            if state.cursor is None:
                state.cursor = cursor
        await session.commit()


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
    progress: Progress | None = None,
) -> list[DatasetResult]:
    async with deps.sessionmaker() as session:
        source = await session.get(DataSource, source_id)
        if source is None or not source.is_active:
            raise SyncError("data source missing or inactive")
        _assert_allowed(deps, source)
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

    # Every request re-checks the gate; a closed gate stops the run before the next request.
    client.guard = lambda: _assert_allowed(deps, source)
    results: list[DatasetResult] = []
    failed = False
    try:
        _check_manifest(await client.manifest(), source)
        results.append(
            await _step(progress, "labels", _sync_labels(deps, client, source, page_size))
        )
        feed = await _feed(deps, client, source)
        if feed is None or not feed["snapshot_done"]:
            # Snapshot via the legacy cursors. With a change feed every snapshot row carries
            # the head revision, so any later change (seq > head) wins over it in silver.
            extra = {"source_revision": feed["head"]} if feed else None
            snapshot = [
                await _step(
                    progress,
                    dataset,
                    _sync_records(
                        deps,
                        client,
                        source,
                        dataset,
                        page_size=page_size,
                        batch_records=batch_records,
                        max_batches=max_batches,
                        extra=extra,
                        progress=progress,
                    ),
                )
                for dataset in RECORD_DATASETS
            ]
            results.extend(snapshot)
            failed = any(o.error is not None for o in snapshot)
            if feed and not failed and all(o.complete for o in snapshot):
                feed["snapshot_done"] = True
                await _save_feed(deps, source, feed)
                await _start_change_cursors(deps, source, feed["head_cursor"])
        if feed and feed["snapshot_done"] and not failed:
            for dataset in RECORD_DATASETS:
                outcome = await _step(
                    progress,
                    f"{dataset}:changes",
                    _sync_records(
                        deps,
                        client,
                        source,
                        dataset,
                        page_size=page_size,
                        batch_records=batch_records,
                        max_batches=max_batches,
                        mode="changes",
                        progress=progress,
                    ),
                )
                results.append(outcome)
                failed = failed or outcome.error is not None
            if not failed:
                results.append(
                    await _step(
                        progress,
                        "invalidations",
                        _sync_invalidations(deps, client, source, page_size),
                    )
                )
        results.append(
            await _step(progress, "deletions", _sync_deletions(deps, client, source, page_size))
        )
    except (EduExportError, SyncError, AppError) as exc:
        # AppError: the source reports a contract version with no active contract here
        # (e.g. it upgraded before the new contract was approved). Nothing was imported
        # and no cursor moved; the run is recorded as failed instead of crashing.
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
                    r.dataset: {
                        "records": r.records,
                        "batches": r.batches,
                        "received": r.received,
                        "duplicates": r.duplicates,
                        "rejected": r.rejected,
                    }
                    for r in results
                },
                "errors": [r.error for r in results if r.error],
                "synthetic": source.is_synthetic,
            },
        )
        await session.commit()
    return results


async def reset_source_sync(deps: PipelineDeps, source_id: uuid.UUID, reason: str) -> int:
    """Forget every cursor of one source so the next sync takes a new change head and
    re-reads the full snapshot (after the source database was restored or replaced, see
    docs/SYNC_ENGINE.md). Nothing in the warehouse is deleted: re-imported rows replace
    the older ones (ReplacingMergeTree). Refused while an import of this source is pending.
    Returns the number of sync states removed."""
    if not reason.strip():
        raise SyncError("a reason is required")
    async with deps.sessionmaker() as session:
        source = await session.get(DataSource, source_id)
        if source is None:
            raise SyncError("data source not found")
        states = list(
            await session.scalars(select(SyncState).where(SyncState.source_id == source_id))
        )
        pending = [s.dataset for s in states if s.pending_job_id is not None]
        if pending:
            raise SyncError(f"imports still pending for {', '.join(pending)}; retry later")
        for state in states:
            await session.delete(state)
        record(
            session,
            SYSTEM,
            action="sync.reset",
            organization_id=source.organization_id,
            resource_type="data_source",
            resource_id=source.id,
            metadata={"states": len(states), "reason": reason[:200]},
        )
        await session.commit()
    return len(states)
