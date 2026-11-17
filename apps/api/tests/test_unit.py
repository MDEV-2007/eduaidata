"""Pure unit tests: no database."""

from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path

from eduintel.core.logging import JsonFormatter, redact
from eduintel.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from eduintel.modules.identity.principal import Grant, Principal
from eduintel.modules.identity.rbac import (
    ROLE_PERMISSIONS,
    Permission,
    Role,
    validate_role_scope,
)

SECRET = "s" * 40
SECURITY_MD = Path(__file__).resolve().parents[3] / "docs" / "SECURITY.md"

# Column order of the matrix in docs/SECURITY.md section 4.
DOC_COLUMNS = [
    Role.SUPER_ADMIN,
    Role.PLATFORM_ADMIN,
    Role.DATA_ENGINEER,
    Role.DATA_ANALYST,
    Role.ML_ENGINEER,
    Role.RESEARCHER,
    Role.ORGANIZATION_ADMIN,
    Role.API_CONSUMER,
]


def test_redact_removes_secrets_and_pii() -> None:
    out = redact(
        {
            "password": "hunter2",
            "nested": {"Authorization": "Bearer abc.def"},
            "note": "contact a.b@example.com or +998 90 123 45 67",
            "count": 3,
        }
    )
    assert out["password"] == "[REDACTED]"
    assert out["nested"]["Authorization"] == "[REDACTED]"
    assert "example.com" not in out["note"]
    assert "123 45 67" not in out["note"]
    assert out["count"] == 3


def test_json_formatter_redacts_message_and_extra() -> None:
    record = logging.makeLogRecord(
        {"msg": "login by x@y.uz", "levelname": "INFO", "name": "t", "token": "abc"}
    )
    payload = json.loads(JsonFormatter().format(record))
    assert "x@y.uz" not in payload["msg"]
    assert payload["extra"]["token"] == "[REDACTED]"


def test_password_hash_roundtrip() -> None:
    hashed = hash_password("a-long-password-123")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "a-long-password-123")
    assert not verify_password(hashed, "wrong")
    assert not verify_password(None, "anything")


def test_access_token_roundtrip_and_tamper() -> None:
    uid, sid = uuid.uuid4(), uuid.uuid4()
    token, _ = create_access_token(
        user_id=uid, session_id=sid, mfa=True, secret=SECRET, issuer="ei", ttl_seconds=60
    )
    claims = decode_access_token(token, secret=SECRET, issuer="ei")
    assert claims is not None
    assert (claims.user_id, claims.session_id, claims.mfa) == (uid, sid, True)
    assert decode_access_token(token, secret="x" * 40, issuer="ei") is None
    assert decode_access_token(token, secret=SECRET, issuer="other") is None
    assert decode_access_token(token[:-2] + "aa", secret=SECRET, issuer="ei") is None


def test_rbac_matrix_matches_security_doc() -> None:
    rows = re.findall(r"^\| `([a-z:]+)` \|(.*)\|\s*$", SECURITY_MD.read_text("utf-8"), re.M)
    assert rows, "permission matrix not found in SECURITY.md"
    documented: dict[Role, set[str]] = {role: set() for role in DOC_COLUMNS}
    for perm, cells in rows:
        values = [c.strip() for c in cells.split("|")]
        assert len(values) == len(DOC_COLUMNS), perm
        for role, value in zip(DOC_COLUMNS, values, strict=True):
            if value:
                documented[role].add(perm)
    assert {p for _, ps in documented.items() for p in ps} <= {p.value for p in Permission}
    for role in Role:
        assert documented[role] == {p.value for p in ROLE_PERMISSIONS[role]}, role


def test_role_scope_rules() -> None:
    assert validate_role_scope(Role.SUPER_ADMIN, has_organization=True)
    assert validate_role_scope(Role.ORGANIZATION_ADMIN, has_organization=False)
    assert validate_role_scope(Role.DATA_ANALYST, has_organization=True) is None
    assert validate_role_scope(Role.DATA_ANALYST, has_organization=False) is None


def _principal(*grants: Grant, mfa_verified: bool = True, mfa_enabled: bool = True) -> Principal:
    return Principal(
        user_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        email="p@example.com",
        mfa_enabled=mfa_enabled,
        mfa_verified=mfa_verified,
        grants=grants,
        require_mfa_for_privileged=True,
    )


def test_principal_scopes() -> None:
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    p = _principal(Grant(Role.ORGANIZATION_ADMIN, org_a), Grant(Role.DATA_ANALYST, org_b))
    assert p.has(Permission.USER_MANAGE, org_a)
    assert not p.has(Permission.USER_MANAGE, org_b)
    assert not p.has(Permission.USER_MANAGE)  # no platform scope
    assert p.scope(Permission.GOLD_READ).org_ids == {org_a, org_b}
    assert p.can_grant(Role.DATA_ANALYST, org_a)
    assert not p.can_grant(Role.DATA_ENGINEER, org_a)
    assert not p.can_grant(Role.DATA_ANALYST, org_b)


def test_privileged_grants_withheld_without_mfa() -> None:
    p = _principal(Grant(Role.PLATFORM_ADMIN, None), mfa_verified=False, mfa_enabled=False)
    assert p.mfa_enrollment_required
    assert not p.has(Permission.ORG_MANAGE)
    assert p.permissions() == frozenset()


def test_platform_admin_cannot_grant_platform_roles() -> None:
    p = _principal(Grant(Role.PLATFORM_ADMIN, None))
    assert not p.can_grant(Role.SUPER_ADMIN, None)
    assert not p.can_grant(Role.PLATFORM_ADMIN, None)
    assert p.can_grant(Role.DATA_ENGINEER, None)
