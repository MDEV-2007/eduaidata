"""Data source registry and data contract lifecycle."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from eduintel.core.pii import PII_PATTERNS
from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.data_sources.contract_spec import (
    ContractParseError,
    ContractSpec,
    parse_contract,
)
from eduintel.modules.data_sources.models import (
    ContractStatus,
    DataContract,
    DataSource,
    DimensionLabel,
    IntegrationMethod,
    LabelKind,
    SourceType,
)
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.organizations.models import Organization


async def create_source(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    organization_id: uuid.UUID,
    name: str,
    slug: str,
    source_type: SourceType,
    integration_method: IntegrationMethod,
    retention_policy: str,
) -> DataSource:
    if not principal.has(Permission.SOURCE_MANAGE, organization_id):
        raise PermissionDeniedError("Missing permission: source:manage")
    if await session.get(Organization, organization_id) is None:
        raise NotFoundError("Organization not found")
    source = DataSource(
        id=uuid.uuid4(),
        organization_id=organization_id,
        name=name.strip(),
        slug=slug,
        source_type=source_type.value,
        integration_method=integration_method.value,
        is_synthetic=source_type is SourceType.SYNTHETIC,
        is_active=True,
        retention_policy=retention_policy,
        data_quality_status="unknown",
        created_by=principal.user_id,
    )
    session.add(source)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("A source with this slug already exists") from exc
    record(
        session,
        ctx,
        action="source.created",
        organization_id=organization_id,
        resource_type="data_source",
        resource_id=source.id,
        metadata={"source_type": source_type.value, "synthetic": source.is_synthetic},
    )
    await session.commit()
    await session.refresh(source)
    return source


def _readable_scope(principal: Principal) -> frozenset[uuid.UUID] | None:
    scopes = [principal.scope(p) for p in (Permission.SOURCE_MANAGE, Permission.INGESTION_RUN)]
    if any(s.all_orgs for s in scopes):
        return None
    return frozenset().union(*(s.org_ids for s in scopes))


async def list_sources(
    session: AsyncSession, principal: Principal, *, limit: int, offset: int
) -> Sequence[DataSource]:
    scope = _readable_scope(principal)
    stmt = select(DataSource).order_by(DataSource.name, DataSource.id).limit(limit).offset(offset)
    if scope is not None:
        if not scope:
            raise PermissionDeniedError("Missing permission: source:manage or ingestion:run")
        stmt = stmt.where(DataSource.organization_id.in_(scope))
    return (await session.scalars(stmt)).all()


async def get_source(
    session: AsyncSession, principal: Principal, source_id: uuid.UUID
) -> DataSource:
    source = await session.get(DataSource, source_id)
    scope = _readable_scope(principal)
    if source is None or (scope is not None and source.organization_id not in scope):
        raise NotFoundError("Data source not found")
    return source


def spec_document(spec: ContractSpec) -> dict[str, object]:
    document: dict[str, object] = spec.model_dump(mode="json", by_alias=True)
    return document


def spec_hash(document: dict[str, object]) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()


async def create_contract(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    source_id: uuid.UUID,
    document: str,
) -> DataContract:
    source = await get_source(session, principal, source_id)
    if not principal.has(Permission.SOURCE_MANAGE, source.organization_id):
        raise PermissionDeniedError("Missing permission: source:manage")
    try:
        spec = parse_contract(document)
    except ContractParseError as exc:
        raise AppError(str(exc), code="invalid_contract") from exc
    stored = spec_document(spec)
    contract = DataContract(
        id=uuid.uuid4(),
        source_id=source.id,
        organization_id=source.organization_id,
        dataset=spec.contract.value,
        version=spec.version,
        status=ContractStatus.DRAFT.value,
        spec=stored,
        spec_sha256=spec_hash(stored),
        created_by=principal.user_id,
    )
    session.add(contract)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("This contract version already exists for the source") from exc
    record(
        session,
        ctx,
        action="contract.drafted",
        organization_id=source.organization_id,
        resource_type="data_contract",
        resource_id=contract.id,
        metadata={"dataset": contract.dataset, "version": contract.version},
    )
    await session.commit()
    return contract


async def list_contracts(
    session: AsyncSession, principal: Principal, *, source_id: uuid.UUID
) -> Sequence[DataContract]:
    source = await get_source(session, principal, source_id)
    stmt = (
        select(DataContract)
        .where(DataContract.source_id == source.id)
        .order_by(DataContract.dataset, DataContract.created_at.desc())
    )
    return (await session.scalars(stmt)).all()


async def _get_contract(
    session: AsyncSession, principal: Principal, contract_id: uuid.UUID
) -> tuple[DataContract, DataSource]:
    contract = await session.get(DataContract, contract_id, with_for_update=True)
    if contract is None:
        raise NotFoundError("Contract not found")
    source = await get_source(session, principal, contract.source_id)
    return contract, source


async def approve_contract(
    session: AsyncSession, ctx: AuditContext, principal: Principal, *, contract_id: uuid.UUID
) -> DataContract:
    contract, source = await _get_contract(session, principal, contract_id)
    if not principal.has(Permission.CONTRACT_APPROVE, source.organization_id):
        raise PermissionDeniedError("Missing permission: contract:approve")
    if contract.status != ContractStatus.DRAFT.value:
        raise ConflictError(f"Contract is {contract.status}, only drafts can be approved")
    if not source.is_synthetic:
        # Real data: four-eyes and a recorded legal basis (docs/DATA_GOVERNANCE.md 7, 9).
        if contract.created_by == principal.user_id:
            raise PermissionDeniedError("A contract cannot be approved by its author")
        if contract.spec.get("legal_basis") == "pending":
            raise AppError(
                "Legal basis is pending; real-data contracts cannot be activated",
                code="legal_basis_pending",
            )
    contract.status = ContractStatus.ACTIVE.value
    contract.approved_by = principal.user_id
    contract.approved_at = datetime.now(UTC)
    record(
        session,
        ctx,
        action="contract.approved",
        organization_id=source.organization_id,
        resource_type="data_contract",
        resource_id=contract.id,
        metadata={"dataset": contract.dataset, "version": contract.version},
    )
    await session.commit()
    return contract


async def deprecate_contract(
    session: AsyncSession, ctx: AuditContext, principal: Principal, *, contract_id: uuid.UUID
) -> DataContract:
    contract, source = await _get_contract(session, principal, contract_id)
    if not principal.has(Permission.CONTRACT_APPROVE, source.organization_id):
        raise PermissionDeniedError("Missing permission: contract:approve")
    if contract.status != ContractStatus.ACTIVE.value:
        raise ConflictError("Only active contracts can be deprecated")
    contract.status = ContractStatus.DEPRECATED.value
    record(
        session,
        ctx,
        action="contract.deprecated",
        organization_id=source.organization_id,
        resource_type="data_contract",
        resource_id=contract.id,
    )
    await session.commit()
    return contract


async def active_contract(
    session: AsyncSession, *, source_id: uuid.UUID, dataset: str, version: str
) -> DataContract | None:
    return await session.scalar(
        select(DataContract).where(
            DataContract.source_id == source_id,
            DataContract.dataset == dataset,
            DataContract.version == version,
            DataContract.status == ContractStatus.ACTIVE.value,
        )
    )


MAX_LABELS = 5000


async def set_labels(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    source_id: uuid.UUID,
    kind: LabelKind,
    items: list[tuple[str, str]],
) -> int:
    """Upsert names for source keys. IDs are derived exactly like contract ``uuid5``
    transforms, so labels line up with warehouse IDs without exposing source keys."""
    source = await get_source(session, principal, source_id)
    if not principal.has(Permission.SOURCE_MANAGE, source.organization_id):
        raise PermissionDeniedError("Missing permission: source:manage")
    return await upsert_labels(session, ctx, source=source, kind=kind, items=items)


async def upsert_labels(
    session: AsyncSession,
    ctx: AuditContext,
    *,
    source: DataSource,
    kind: LabelKind,
    items: list[tuple[str, str]],
) -> int:
    """Shared by the labels API and the pull sync engine (already authorized source)."""
    if len(items) > MAX_LABELS:
        raise AppError(f"At most {MAX_LABELS} labels per request", code="too_many_labels")
    for _, label in items:
        if any(re.search(p, label) for p in PII_PATTERNS.values()):
            raise AppError("Labels must not contain contact details", code="pii_detected")
    rows = [
        {
            "organization_id": source.organization_id,
            "kind": kind.value,
            "entity_id": uuid.uuid5(source.id, key),
            "source_id": source.id,
            "label": label.strip(),
        }
        for key, label in items
    ]
    if rows:
        stmt = insert(DimensionLabel).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["organization_id", "kind", "entity_id"],
            set_={"label": stmt.excluded.label, "source_id": stmt.excluded.source_id},
        )
        await session.execute(stmt)
    record(
        session,
        ctx,
        action="labels.updated",
        organization_id=source.organization_id,
        resource_type="data_source",
        resource_id=source.id,
        metadata={"kind": kind.value, "count": len(rows)},
    )
    await session.commit()
    return len(rows)


async def labels_for(
    session: AsyncSession, *, organization_id: uuid.UUID, kind: LabelKind
) -> dict[uuid.UUID, str]:
    rows = await session.execute(
        select(DimensionLabel.entity_id, DimensionLabel.label).where(
            DimensionLabel.organization_id == organization_id,
            DimensionLabel.kind == kind.value,
        )
    )
    return {entity_id: label for entity_id, label in rows.all()}
