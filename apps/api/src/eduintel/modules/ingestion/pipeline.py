"""Import pipeline (docs/ARCHITECTURE.md section 5).

receive -> integrity -> contract/schema -> privacy -> quality -> transform
        -> bronze -> silver -> dataset version -> gold -> report

Two passes over the file: pass 1 validates everything (nothing is written if the file
contains unknown fields, direct identifiers or too many bad rows); pass 2 re-validates
chunk by chunk and loads accepted rows. Memory is bounded by the chunk size.
Every stage is idempotent, so a crashed job can simply be run again.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eduintel.core.config import Settings
from eduintel.modules.audit.service import ActorType, AuditContext, Outcome, record
from eduintel.modules.data_sources.contract_spec import ContractSpec
from eduintel.modules.data_sources.models import DataContract, DataSource, QualityStatus
from eduintel.modules.datasets.models import Layer
from eduintel.modules.datasets.service import new_version, published_version
from eduintel.modules.ingestion.models import TERMINAL_STATUSES, ImportJob, JobStatus
from eduintel.modules.ingestion.storage import ObjectStore
from eduintel.modules.ingestion.validation import (
    MAX_SAMPLE_ROWS,
    FileFormatError,
    read_chunks,
    validate_chunk,
)
from eduintel.modules.research.service import pinned_gold_versions
from eduintel.modules.warehouse import gold
from eduintel.modules.warehouse.canonical import DATASETS, SYSTEM_COLUMNS, ColumnKind

logger = logging.getLogger(__name__)
SYSTEM_CTX = AuditContext(ActorType.SYSTEM, None, None, None)


@dataclass(frozen=True, slots=True)
class PipelineDeps:
    settings: Settings
    sessionmaker: async_sessionmaker[AsyncSession]
    store: ObjectStore
    clickhouse: Any  # clickhouse_connect AsyncClient


class PipelineError(Exception):
    def __init__(self, code: str, message: str, report: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.report = report or {}


@dataclass(slots=True)
class Pass1Summary:
    total_rows: int = 0
    rejected_row_ids: set[int] = field(default_factory=set)
    rejections: dict[str, list[int]] = field(default_factory=lambda: defaultdict(list))
    rejection_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    pii_hits: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    unknown_fields: set[str] = field(default_factory=set)

    def rejection_report(self) -> dict[str, Any]:
        return {
            rule: {"count": self.rejection_counts[rule], "sample_rows": rows[:MAX_SAMPLE_ROWS]}
            for rule, rows in sorted(self.rejections.items())
        }


def _sha256(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


STALE_PROCESSING = timedelta(hours=1)  # matches the worker job timeout


async def _claim(deps: PipelineDeps, job_id: uuid.UUID) -> bool:
    """Atomically move pending -> processing. A processing job is only re-claimed once it
    is older than the worker timeout (its worker died); otherwise a duplicate is skipped."""
    async with deps.sessionmaker() as session:
        job = await session.get(ImportJob, job_id, with_for_update=True)
        if job is None or JobStatus(job.status) in TERMINAL_STATUSES:
            return False
        if job.status == JobStatus.PROCESSING.value and (
            job.started_at is None or job.started_at > datetime.now(UTC) - STALE_PROCESSING
        ):
            return False
        job.status = JobStatus.PROCESSING.value
        job.started_at = datetime.now(UTC)
        job.attempts += 1
        await session.commit()
        return True


async def process_import(deps: PipelineDeps, job_id: uuid.UUID) -> None:
    if not await _claim(deps, job_id):
        logger.info("import job skipped", extra={"job_id": str(job_id)})
        return
    async with deps.sessionmaker() as session:
        job = await session.get(ImportJob, job_id)
        contract = await session.get(DataContract, job.contract_id) if job else None
        if job is None or contract is None:
            return
        spec = ContractSpec.model_validate(contract.spec)
    try:
        with tempfile.TemporaryDirectory(prefix="ei-import-") as tmp:
            path = Path(tmp) / f"payload.{job.file_format}"
            await deps.store.download(job.file_key, path)
            sha, size = _sha256(path)
            if sha != job.file_sha256 or size != job.file_size_bytes:
                raise PipelineError("integrity_error", "Stored file does not match checksum")
            summary = await asyncio.to_thread(_pass1, deps, job, spec, path)
            accepted = await _pass2(deps, job, spec, path, summary)
        await _promote(deps, job, spec, summary, accepted)
    except PipelineError as failure:
        await _fail(deps, job_id, failure)
    except Exception:
        logger.exception("import job crashed", extra={"job_id": str(job_id)})
        await _fail(
            deps,
            job_id,
            PipelineError("internal_error", "Processing failed; the job can be retried"),
        )


def _pass1(deps: PipelineDeps, job: ImportJob, spec: ContractSpec, path: Path) -> Pass1Summary:
    summary = Pass1Summary()
    declared = {f.name for f in spec.fields}
    try:
        for chunk in read_chunks(path, job.file_format, declared, deps.settings.import_chunk_rows):
            summary.unknown_fields |= chunk.unknown_fields
            if summary.unknown_fields:
                break  # fatal; no need to read further
            result = validate_chunk(chunk, spec, job.source_id)
            summary.total_rows += result.total_rows
            for rule, rows in result.rejections.items():
                summary.rejection_counts[rule] += len(rows)
                summary.rejected_row_ids.update(rows)
                kept = summary.rejections[rule]
                kept.extend(rows[: max(0, MAX_SAMPLE_ROWS - len(kept))])
            for key, hits in result.pii_hits.items():
                summary.pii_hits[key] += hits
    except (FileFormatError, UnicodeDecodeError) as exc:
        raise PipelineError("file_format_error", "File could not be parsed") from exc

    if summary.unknown_fields:
        raise PipelineError(
            "unknown_fields",
            "File contains fields not declared in the contract",
            {"unknown_fields": sorted(summary.unknown_fields)[:50]},
        )
    if summary.pii_hits:
        raise PipelineError(
            "pii_detected",
            "Direct identifiers detected; nothing was loaded",
            {"pii_hits": dict(summary.pii_hits)},
        )
    if summary.total_rows != job.declared_record_count:
        raise PipelineError(
            "record_count_mismatch",
            f"Declared {job.declared_record_count} records, file has {summary.total_rows}",
        )
    if summary.total_rows == 0:
        raise PipelineError("empty_file", "File has no records")
    ratio = len(summary.rejected_row_ids) / summary.total_rows
    if ratio > deps.settings.import_max_reject_ratio:
        raise PipelineError(
            "too_many_rejections",
            f"{ratio:.1%} of rows failed validation "
            f"(limit {deps.settings.import_max_reject_ratio:.1%})",
            {"rejections": summary.rejection_report()},
        )
    return summary


def _to_rows(
    frame: pl.DataFrame, job: ImportJob, spec: ContractSpec, ingested_at: datetime
) -> tuple[list[str], list[list[Any]]]:
    dataset = DATASETS[spec.contract]
    names = [*SYSTEM_COLUMNS, *dataset.column_names]
    version = int(job.created_at.timestamp() * 1000)
    uuid_columns = {c.name for c in dataset.columns if c.kind is ColumnKind.UUID}
    columns: list[list[Any]] = []
    for column in dataset.columns:
        if column.name in frame.columns:
            values = frame[column.name].to_list()
            if column.name in uuid_columns:
                values = [uuid.UUID(v) if v is not None else None for v in values]
        else:
            values = [None] * frame.height
        columns.append(values)
    system = [job.organization_id, job.source_id, job.id, job.is_synthetic, ingested_at]
    revisions = (
        frame["source_revision"].to_list()
        if "source_revision" in frame.columns
        else [None] * frame.height
    )
    rows = [
        [*system, row_version(version, revision), *values]
        for revision, values in zip(revisions, zip(*columns, strict=True), strict=True)
    ]
    return names, rows


REVISION_BASE = 1 << 62  # above any millisecond timestamp, below UInt64 max


def row_version(job_version: int, source_revision: int | None) -> int:
    """ReplacingMergeTree version of a row. A row carrying the source's change sequence
    (eduexport v1.2.0) is ordered by that sequence and always beats rows imported before
    revisions existed; other rows keep the import time, as before."""
    if source_revision is None:
        return job_version
    return REVISION_BASE + int(source_revision)


async def _pass2(
    deps: PipelineDeps, job: ImportJob, spec: ContractSpec, path: Path, summary: Pass1Summary
) -> int:
    table = f"ei_bronze.{spec.contract.value}"
    # A retried job may have left partial bronze rows: clear them first (idempotent).
    await deps.clickhouse.command(
        f"ALTER TABLE {table} DELETE WHERE import_job_id = {{job:UUID}}",
        parameters={"job": job.id},
        settings={"mutations_sync": 2},
    )
    declared = {f.name for f in spec.fields}
    ingested_at = datetime.now(UTC)
    accepted = 0
    for chunk in read_chunks(path, job.file_format, declared, deps.settings.import_chunk_rows):
        result = validate_chunk(chunk, spec, job.source_id)
        if result.accepted.height == 0:
            continue
        names, rows = _to_rows(result.accepted, job, spec, ingested_at)
        await deps.clickhouse.insert(table, rows, column_names=names)
        accepted += len(rows)
    expected = summary.total_rows - len(summary.rejected_row_ids)
    if accepted != expected:
        raise PipelineError("internal_error", "Row count changed between validation passes")
    return accepted


async def _promote(
    deps: PipelineDeps,
    job: ImportJob,
    spec: ContractSpec,
    summary: Pass1Summary,
    accepted: int,
) -> None:
    dataset_name = spec.contract.value
    columns = ", ".join([*SYSTEM_COLUMNS, *DATASETS[spec.contract].column_names])
    await deps.clickhouse.command(
        f"INSERT INTO ei_silver.{dataset_name} ({columns}) "  # noqa: S608 fixed identifiers
        f"SELECT {columns} FROM ei_bronze.{dataset_name} WHERE import_job_id = {{job:UUID}}",
        parameters={"job": job.id},
    )
    rejected = len(summary.rejected_row_ids)
    quality = 100.0 * accepted / summary.total_rows
    status = JobStatus.COMPLETED if rejected == 0 else JobStatus.PARTIALLY_COMPLETED
    lineage = {
        "import_job_ids": [str(job.id)],
        "source_ids": [str(job.source_id)],
        "contract_id": str(job.contract_id),
        "contract_version": spec.version,
        "code_version": deps.settings.code_version,
    }

    async with deps.sessionmaker() as session:
        # Serialize gold rebuilds per tenant and data kind.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"gold:{job.organization_id}:{job.is_synthetic}"},
        )
        source = await session.get(DataSource, job.source_id)
        silver_rows = await gold.silver_row_count(
            deps.clickhouse,
            table=dataset_name,
            organization_id=job.organization_id,
            is_synthetic=job.is_synthetic,
        )
        silver = await new_version(
            session,
            organization_id=job.organization_id,
            name=dataset_name,
            layer=Layer.SILVER,
            is_synthetic=job.is_synthetic,
            row_count=silver_rows,
            quality_score=quality,
            retention_policy=source.retention_policy if source else "silver_24m",
            lineage=lineage,
        )
        published = await published_version(
            session,
            organization_id=job.organization_id,
            name=gold.GOLD_DATASET,
            is_synthetic=job.is_synthetic,
        )
        gold_version = await new_version(
            session,
            organization_id=job.organization_id,
            name=gold.GOLD_DATASET,
            layer=Layer.GOLD,
            is_synthetic=job.is_synthetic,
            row_count=0,
            quality_score=quality,
            retention_policy="gold_indefinite",
            lineage={**lineage, "parent_silver_version_id": str(silver.id)},
        )
        # Keep the published build and every build pinned by research analyses/exports.
        keep = await pinned_gold_versions(session, gold_version.dataset_id)
        if published:
            keep.add(published.version)
        builds = await gold.build(
            deps.clickhouse,
            organization_id=job.organization_id,
            is_synthetic=job.is_synthetic,
            version=gold_version.version,
            k=deps.settings.gold_min_cell_size,
            keep_versions=keep,
        )
        gold_version.row_count = sum(b.rows for b in builds)
        gold_report: dict[str, Any] = {
            "dataset": gold.GOLD_DATASET,
            "version": gold_version.version,
            "published_version": published.version if published else None,
            "tables": {b.table: {"rows": b.rows, "suppressed_cells": b.suppressed} for b in builds},
        }

        db_job = await session.get(ImportJob, job.id, with_for_update=True)
        if db_job is None:
            raise PipelineError("internal_error", "Import job disappeared")
        now = datetime.now(UTC)
        db_job.status = status.value
        db_job.total_rows = summary.total_rows
        db_job.accepted_rows = accepted
        db_job.rejected_rows = rejected
        db_job.finished_at = now
        db_job.error_code = None
        db_job.error_message = None
        db_job.report = {
            "stages": ["integrity", "contract", "privacy", "quality", "bronze", "silver", "gold"],
            "rejections": summary.rejection_report(),
            "silver": {"dataset": dataset_name, "version": silver.version, "rows": silver_rows},
            "gold": gold_report,
            "k_threshold": deps.settings.gold_min_cell_size,
        }
        if source:
            source.last_successful_sync_at = now
            source.data_quality_status = (
                QualityStatus.HEALTHY if rejected == 0 else QualityStatus.DEGRADED
            ).value
        record(
            session,
            SYSTEM_CTX,
            action="import.completed",
            organization_id=job.organization_id,
            resource_type="import_job",
            resource_id=job.id,
            metadata={"accepted": accepted, "rejected": rejected, "status": status.value},
        )
        await session.commit()
    logger.info(
        "import job finished",
        extra={"job_id": str(job.id), "status": status.value, "accepted": accepted},
    )


async def _fail(deps: PipelineDeps, job_id: uuid.UUID, failure: PipelineError) -> None:
    async with deps.sessionmaker() as session:
        job = await session.get(ImportJob, job_id, with_for_update=True)
        if job is None:
            return
        now = datetime.now(UTC)
        job.status = JobStatus.FAILED.value
        job.error_code = failure.code
        job.error_message = failure.message[:500]
        job.report = {**failure.report, "failed_stage": failure.code}
        job.finished_at = now
        source = await session.get(DataSource, job.source_id)
        if source:
            source.last_failed_sync_at = now
            source.data_quality_status = QualityStatus.FAILING.value
        record(
            session,
            SYSTEM_CTX,
            action="import.failed",
            outcome=Outcome.DENIED if failure.code == "pii_detected" else Outcome.FAILURE,
            organization_id=job.organization_id,
            resource_type="import_job",
            resource_id=job.id,
            metadata={"code": failure.code},
        )
        await session.commit()
    if failure.code == "pii_detected":
        logger.warning("SECURITY: direct identifiers in upload", extra={"job_id": str(job_id)})
