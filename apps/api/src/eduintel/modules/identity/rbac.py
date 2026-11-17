"""Role and permission catalog.

The catalog lives in code, not in the database: changing who may do what is a reviewed
code change, not a runtime edit. The database stores only role *assignments*.
Source of truth for the matrix: docs/SECURITY.md section 4.
"""

from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    SUPER_ADMIN = "super_admin"
    PLATFORM_ADMIN = "platform_admin"
    DATA_ENGINEER = "data_engineer"
    DATA_ANALYST = "data_analyst"
    ML_ENGINEER = "ml_engineer"
    RESEARCHER = "researcher"
    ORGANIZATION_ADMIN = "organization_admin"
    API_CONSUMER = "api_consumer"


class Permission(StrEnum):
    SYSTEM_MANAGE = "system:manage"
    ORG_READ = "org:read"
    ORG_MANAGE = "org:manage"
    USER_MANAGE = "user:manage"
    SOURCE_MANAGE = "source:manage"
    CONTRACT_APPROVE = "contract:approve"
    INGESTION_RUN = "ingestion:run"
    BRONZE_READ = "bronze:read"
    SILVER_READ = "silver:read"
    SILVER_READ_APPROVED = "silver:read:approved"
    GOLD_READ = "gold:read"
    DATASET_PREPARE = "dataset:prepare"
    DATASET_PROMOTE = "dataset:promote"
    DATASET_EXPORT_REQUEST = "dataset:export:request"
    DATASET_EXPORT_APPROVE = "dataset:export:approve"
    MODEL_TRAIN = "model:train"
    MODEL_APPROVE = "model:approve"
    PRIVACY_CONFIGURE = "privacy:configure"
    APIKEY_MANAGE = "apikey:manage"
    AUDIT_READ = "audit:read"


P = Permission

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.SUPER_ADMIN: frozenset(
        {
            P.SYSTEM_MANAGE,
            P.ORG_READ,
            P.ORG_MANAGE,
            P.USER_MANAGE,
            P.SOURCE_MANAGE,
            P.CONTRACT_APPROVE,
            P.INGESTION_RUN,
            P.GOLD_READ,
            P.DATASET_PROMOTE,
            P.DATASET_EXPORT_APPROVE,
            P.MODEL_APPROVE,
            P.PRIVACY_CONFIGURE,
            P.APIKEY_MANAGE,
            P.AUDIT_READ,
        }
    ),
    Role.PLATFORM_ADMIN: frozenset(
        {
            P.ORG_READ,
            P.ORG_MANAGE,
            P.USER_MANAGE,
            P.SOURCE_MANAGE,
            P.CONTRACT_APPROVE,
            P.INGESTION_RUN,
            P.GOLD_READ,
            P.DATASET_PROMOTE,
            P.DATASET_EXPORT_APPROVE,
            P.MODEL_APPROVE,
            P.APIKEY_MANAGE,
            P.AUDIT_READ,
        }
    ),
    Role.DATA_ENGINEER: frozenset(
        {
            P.ORG_READ,
            P.SOURCE_MANAGE,
            P.INGESTION_RUN,
            P.BRONZE_READ,
            P.SILVER_READ,
            P.GOLD_READ,
            P.DATASET_PREPARE,
            P.DATASET_EXPORT_REQUEST,
        }
    ),
    Role.DATA_ANALYST: frozenset({P.ORG_READ, P.GOLD_READ, P.DATASET_EXPORT_REQUEST}),
    Role.ML_ENGINEER: frozenset(
        {P.ORG_READ, P.SILVER_READ_APPROVED, P.GOLD_READ, P.DATASET_EXPORT_REQUEST, P.MODEL_TRAIN}
    ),
    Role.RESEARCHER: frozenset({P.ORG_READ, P.GOLD_READ, P.DATASET_EXPORT_REQUEST}),
    Role.ORGANIZATION_ADMIN: frozenset(
        {P.ORG_READ, P.ORG_MANAGE, P.USER_MANAGE, P.GOLD_READ, P.APIKEY_MANAGE, P.AUDIT_READ}
    ),
    Role.API_CONSUMER: frozenset({P.ORG_READ, P.GOLD_READ}),
}

# Roles that may only be held platform-wide (organization_id IS NULL).
PLATFORM_ONLY_ROLES = frozenset({Role.SUPER_ADMIN, Role.PLATFORM_ADMIN})
# Roles that must be bound to one organization.
ORGANIZATION_ONLY_ROLES = frozenset({Role.ORGANIZATION_ADMIN, Role.API_CONSUMER})
# Roles whose permissions are withheld until the session is MFA-verified.
PRIVILEGED_ROLES = frozenset({Role.SUPER_ADMIN, Role.PLATFORM_ADMIN, Role.DATA_ENGINEER})

# Which roles each role may grant. Scope is checked separately (USER_MANAGE in the org).
GRANTABLE_ROLES: dict[Role, frozenset[Role]] = {
    Role.SUPER_ADMIN: frozenset(Role),
    Role.PLATFORM_ADMIN: frozenset(Role) - PLATFORM_ONLY_ROLES,
    Role.ORGANIZATION_ADMIN: frozenset(
        {Role.ORGANIZATION_ADMIN, Role.DATA_ANALYST, Role.RESEARCHER, Role.API_CONSUMER}
    ),
}


def validate_role_scope(role: Role, *, has_organization: bool) -> str | None:
    """Return an error message if the role cannot be held at the given scope."""
    if role in PLATFORM_ONLY_ROLES and has_organization:
        return f"Role '{role}' can only be assigned platform-wide"
    if role in ORGANIZATION_ONLY_ROLES and not has_organization:
        return f"Role '{role}' must be assigned within an organization"
    return None
