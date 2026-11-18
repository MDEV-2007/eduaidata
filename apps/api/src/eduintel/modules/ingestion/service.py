"""Upload intake and import job management (API side; processing runs in the worker)."""

from __future__ import annotations

import hashlib
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.config import Settings
from eduintel.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.data_sources import service as sources
from eduintel.modules.data_sources.contract_spec import ContractSpec
from eduintel.modules.data_sources.models import DataSource
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.ingestion.models import ImportJob, JobStatus
from eduintel.modules.ingestion.queue import JobQueue
from eduintel.modules.ingestion.storage import ObjectStore

_SNIFF_BYTES = 8192
UPLOAD_PREFIX = "uploads/"  # bucket lifecycle expiry applies to this prefix only


@dataclass(frozen=True, slots=True)
class UploadManifest:
    dataset: str
    contract_version: str
    record_count: int
    sha256: str
    is_synthetic: bool


@dataclass(frozen=True, slots=True)
class IntakeResult:
    job: ImportJob
    deduplicated: bool


def _spool(stream: BinaryIO, limit_bytes: int, directory: Path) -> tuple[Path, str, int]:
    """Copy the upload to a private temp file, hashing and size-limiting on the way."""
    digest = hashlib.sha256()
    size = 0
    path = directory / "upload.bin"
    with path.open("wb") as out:
        while block := stream.read(1 << 20):
            if size == 0 and b"\x00" in block[:_SNIFF_BYTES]:
                raise AppError("Binary content is not accepted", code="invalid_file")
            size += len(block)
            if size > limit_bytes:
                raise AppError("File exceeds the size limit", code="file_too_large")
            digest.update(block)
            out.write(block)
    if size == 0:
        raise AppError("File is empty", code="invalid_file")
    return path, digest.hexdigest(), size


async def create_import(
    session: AsyncSession,
    settings: Settings,
    store: ObjectStore,
    queue: JobQueue,
    ctx: AuditContext,
    principal: Principal,
    *,
    source_id: uuid.UUID,
    manifest: UploadManifest,
    filename: str,
    stream: BinaryIO,
) -> IntakeResult:
    source = await sources.get_source(session, principal, source_id)
    if not principal.has(Permission.INGESTION_RUN, source.organization_id):
        raise PermissionDeniedError("Missing permission: ingestion:run")
    return await intake(
        session,
        settings,
        store,
        queue,
        ctx,
        source=source,
        manifest=manifest,
        filename=filename,
        stream=stream,
        created_by=principal.user_id,
    )


async def intake(
    session: AsyncSession,
    settings: Settings,
    store: ObjectStore,
    queue: JobQueue | None,
    ctx: AuditContext,
    *,
    source: DataSource,
    manifest: UploadManifest,
    filename: str,
    stream: BinaryIO,
    created_by: uuid.UUID | None,
) -> IntakeResult:
    """Validate and store one payload for an already authorized source. Shared by the
    upload API and the pull sync engine, so both go through identical checks."""
    if not source.is_active:
        raise ConflictError("Data source is inactive")
    if manifest.is_synthetic != source.is_synthetic:
        raise AppError(
            "is_synthetic does not match the data source", code="synthetic_flag_mismatch"
        )
    contract = await sources.active_contract(
        session,
        source_id=source.id,
        dataset=manifest.dataset,
        version=manifest.contract_version,
    )
    if contract is None:
        raise AppError("No active contract with this dataset and version", code="unknown_contract")
    spec = ContractSpec.model_validate(contract.spec)
    fmt = spec.delivery.format
    if not filename.lower().endswith(f".{fmt}"):
        raise AppError(f"Contract expects a .{fmt} file", code="invalid_file")

    limit = min(spec.delivery.max_file_mb, settings.upload_max_mb) * 1024 * 1024
    with tempfile.TemporaryDirectory(prefix="ei-upload-") as tmp:
        path, sha, size = _spool(stream, limit, Path(tmp))
        if sha != manifest.sha256.lower():
            raise AppError("SHA-256 does not match the manifest", code="checksum_mismatch")

        existing = await session.scalar(
            select(ImportJob).where(
                ImportJob.source_id == source.id,
                ImportJob.contract_id == contract.id,
                ImportJob.file_sha256 == sha,
            )
        )
        if existing is not None:
            return IntakeResult(existing, deduplicated=True)

        job_id = uuid.uuid4()
        key = f"{UPLOAD_PREFIX}{source.organization_id}/{source.id}/{job_id}.{fmt}"
        await store.put_file(key, path)

    job = ImportJob(
        id=job_id,
        organization_id=source.organization_id,
        source_id=source.id,
        contract_id=contract.id,
        dataset=contract.dataset,
        status=JobStatus.PENDING.value,
        is_synthetic=source.is_synthetic,
        file_key=key,
        file_format=fmt,
        file_sha256=sha,
        file_size_bytes=size,
        declared_record_count=manifest.record_count,
        report={},
        attempts=0,
        created_by=created_by,
    )
    session.add(job)
    try:
        await session.flush()
    except IntegrityError:
        # A concurrent identical upload won the race; return its job.
        await session.rollback()
        await store.delete(key)
        winner = await session.scalar(
            select(ImportJob).where(
                ImportJob.source_id == source.id,
                ImportJob.contract_id == contract.id,
                ImportJob.file_sha256 == sha,
            )
        )
        if winner is None:
            raise
        return IntakeResult(winner, deduplicated=True)
    record(
        session,
        ctx,
        action="import.created",
        organization_id=source.organization_id,
        resource_type="import_job",
        resource_id=job.id,
        metadata={"dataset": job.dataset, "size_bytes": size, "synthetic": job.is_synthetic},
    )
    await session.commit()
    await session.refresh(job)
    # If enqueueing fails the job stays pending and the worker's sweep picks it up.
    if queue is not None:
        await queue.enqueue_import(job.id)
    return IntakeResult(job, deduplicated=False)


def _job_scope(principal: Principal) -> frozenset[uuid.UUID] | None:
    scope = principal.scope(Permission.INGESTION_RUN)
    if scope.is_empty:
        raise PermissionDeniedError("Missing permission: ingestion:run")
    return scope.as_filter()


async def list_jobs(
    session: AsyncSession,
    principal: Principal,
    *,
    source_id: uuid.UUID | None,
    status: JobStatus | None,
    limit: int,
    offset: int,
) -> Sequence[ImportJob]:
    org_filter = _job_scope(principal)
    stmt = select(ImportJob).order_by(ImportJob.created_at.desc(), ImportJob.id)
    if org_filter is not None:
        stmt = stmt.where(ImportJob.organization_id.in_(org_filter))
    if source_id is not None:
        stmt = stmt.where(ImportJob.source_id == source_id)
    if status is not None:
        stmt = stmt.where(ImportJob.status == status.value)
    return (await session.scalars(stmt.limit(limit).offset(offset))).all()


async def get_job(session: AsyncSession, principal: Principal, job_id: uuid.UUID) -> ImportJob:
    org_filter = _job_scope(principal)
    job = await session.get(ImportJob, job_id)
    if job is None or (org_filter is not None and job.organization_id not in org_filter):
        raise NotFoundError("Import job not found")
    return job


async def cancel_job(
    session: AsyncSession, ctx: AuditContext, principal: Principal, job_id: uuid.UUID
) -> ImportJob:
    job = await get_job(session, principal, job_id)
    await session.refresh(job, with_for_update=True)
    if job.status != JobStatus.PENDING.value:
        raise ConflictError("Only pending jobs can be cancelled")
    job.status = JobStatus.CANCELLED.value
    record(
        session,
        ctx,
        action="import.cancelled",
        organization_id=job.organization_id,
        resource_type="import_job",
        resource_id=job.id,
    )
    await session.commit()
    return job


async def retry_job(
    session: AsyncSession,
    queue: JobQueue,
    ctx: AuditContext,
    principal: Principal,
    job_id: uuid.UUID,
) -> ImportJob:
    """Only infrastructure failures are retryable; data problems need a corrected file."""
    job = await get_job(session, principal, job_id)
    await session.refresh(job, with_for_update=True)
    if job.status != JobStatus.FAILED.value or job.error_code != "internal_error":
        raise ConflictError("Only jobs that failed with internal_error can be retried")
    if job.file_deleted_at is not None:
        raise ConflictError("The uploaded file has expired; upload it again")
    job.status = JobStatus.PENDING.value
    job.error_code = None
    job.error_message = None
    record(
        session,
        ctx,
        action="import.retried",
        organization_id=job.organization_id,
        resource_type="import_job",
        resource_id=job.id,
    )
    await session.commit()
    await queue.enqueue_import(job.id)
    return job
