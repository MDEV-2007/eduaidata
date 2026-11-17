from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission
from eduintel.modules.organizations.models import Organization


async def list_organizations(
    session: AsyncSession, principal: Principal, *, limit: int, offset: int
) -> Sequence[Organization]:
    scope = principal.scope(Permission.ORG_READ)
    stmt = (
        select(Organization)
        .order_by(Organization.name, Organization.id)
        .limit(limit)
        .offset(offset)
    )
    org_filter = scope.as_filter()
    if org_filter is not None:
        if not org_filter:
            return []
        stmt = stmt.where(Organization.id.in_(org_filter))
    return (await session.scalars(stmt)).all()


async def get_organization(
    session: AsyncSession, principal: Principal, organization_id: uuid.UUID
) -> Organization:
    # Out-of-scope and missing look identical (404) to prevent ID probing.
    if not principal.has(Permission.ORG_READ, organization_id):
        raise NotFoundError("Organization not found")
    org = await session.get(Organization, organization_id)
    if org is None:
        raise NotFoundError("Organization not found")
    return org


async def create_organization(
    session: AsyncSession, ctx: AuditContext, principal: Principal, *, name: str, slug: str
) -> Organization:
    if not principal.has(Permission.ORG_MANAGE):
        raise PermissionDeniedError("Missing permission: org:manage (platform)")
    org = Organization(id=uuid.uuid4(), name=name.strip(), slug=slug, is_active=True)
    session.add(org)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("Organization slug already exists") from exc
    record(
        session,
        ctx,
        action="organization.created",
        organization_id=org.id,
        resource_type="organization",
        resource_id=org.id,
    )
    await session.commit()
    await session.refresh(org)
    return org


async def update_organization(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    organization_id: uuid.UUID,
    *,
    name: str | None,
    is_active: bool | None,
) -> Organization:
    org = await get_organization(session, principal, organization_id)
    if not principal.has(Permission.ORG_MANAGE, organization_id):
        raise PermissionDeniedError("Missing permission: org:manage")
    # Deactivation affects the tenant's access as a whole: platform-level only.
    if is_active is not None and not principal.has(Permission.ORG_MANAGE):
        raise PermissionDeniedError("Only platform admins can change organization status")
    changes: dict[str, object] = {}
    if name is not None and name.strip() != org.name:
        org.name = name.strip()
        changes["name"] = True
    if is_active is not None and is_active != org.is_active:
        org.is_active = is_active
        changes["is_active"] = is_active
    if changes:
        record(
            session,
            ctx,
            action="organization.updated",
            organization_id=org.id,
            resource_type="organization",
            resource_id=org.id,
            metadata=changes,
        )
        await session.commit()
        await session.refresh(org)
    return org
