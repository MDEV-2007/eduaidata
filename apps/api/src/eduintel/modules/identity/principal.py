"""Authenticated principal and organization-scoped permission evaluation."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from eduintel.modules.identity.rbac import (
    GRANTABLE_ROLES,
    PRIVILEGED_ROLES,
    ROLE_PERMISSIONS,
    Permission,
    Role,
)


@dataclass(frozen=True, slots=True)
class Grant:
    role: Role
    organization_id: uuid.UUID | None  # None = platform-wide


@dataclass(frozen=True, slots=True)
class OrgScope:
    """Organizations in which a permission holds. ``all_orgs`` = platform-wide."""

    all_orgs: bool
    org_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)

    def contains(self, organization_id: uuid.UUID) -> bool:
        return self.all_orgs or organization_id in self.org_ids

    @property
    def is_empty(self) -> bool:
        return not self.all_orgs and not self.org_ids

    def as_filter(self) -> frozenset[uuid.UUID] | None:
        """``None`` = no filter (platform-wide); otherwise the permitted org set."""
        return None if self.all_orgs else self.org_ids


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    session_id: uuid.UUID
    email: str
    mfa_enabled: bool
    mfa_verified: bool
    grants: tuple[Grant, ...]
    require_mfa_for_privileged: bool

    @property
    def mfa_enrollment_required(self) -> bool:
        return (
            self.require_mfa_for_privileged
            and not self.mfa_enabled
            and any(g.role in PRIVILEGED_ROLES for g in self.grants)
        )

    @property
    def effective_grants(self) -> tuple[Grant, ...]:
        """Privileged grants are withheld until the session is MFA-verified."""
        if not self.require_mfa_for_privileged or self.mfa_verified:
            return self.grants
        return tuple(g for g in self.grants if g.role not in PRIVILEGED_ROLES)

    def scope(self, permission: Permission) -> OrgScope:
        org_ids: set[uuid.UUID] = set()
        for grant in self.effective_grants:
            if permission not in ROLE_PERMISSIONS[grant.role]:
                continue
            if grant.organization_id is None:
                return OrgScope(all_orgs=True)
            org_ids.add(grant.organization_id)
        return OrgScope(all_orgs=False, org_ids=frozenset(org_ids))

    def has(self, permission: Permission, organization_id: uuid.UUID | None = None) -> bool:
        """Platform-level check if ``organization_id`` is None, else check within that org."""
        scope = self.scope(permission)
        if organization_id is None:
            return scope.all_orgs
        return scope.contains(organization_id)

    def permissions(self) -> frozenset[Permission]:
        perms: set[Permission] = set()
        for grant in self.effective_grants:
            perms |= ROLE_PERMISSIONS[grant.role]
        return frozenset(perms)

    def can_grant(self, role: Role, organization_id: uuid.UUID | None) -> bool:
        """Grant needs USER_MANAGE at the target scope AND a role allowed to grant ``role``."""
        if not self.has(Permission.USER_MANAGE, organization_id):
            return False
        for grant in self.effective_grants:
            allowed = GRANTABLE_ROLES.get(grant.role, frozenset())
            if role not in allowed:
                continue
            if grant.organization_id is None or grant.organization_id == organization_id:
                return True
        return False
