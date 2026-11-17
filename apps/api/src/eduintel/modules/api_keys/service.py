"""API key lifecycle (create, list, rotate, revoke), verification and usage accounting."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eduintel.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from eduintel.modules.api_keys.models import SCOPES, ApiKey, ApiUsageDaily
from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission

ROTATION_GRACE = timedelta(hours=24)
_PREFIX_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _new_key(is_synthetic: bool) -> tuple[str, str, str]:
    """Returns (full key, prefix, hash). Format: ei_<live|syn>_<prefix>_<secret>."""
    prefix = "".join(secrets.choice(_PREFIX_ALPHABET) for _ in range(10))
    secret = secrets.token_urlsafe(32)
    kind = "syn" if is_synthetic else "live"
    full = f"ei_{kind}_{prefix}_{secret}"
    return full, prefix, _hash(full)


@dataclass(frozen=True, slots=True)
class IssuedKey:
    key: ApiKey
    plaintext: str


def _require_manage(principal: Principal, organization_id: uuid.UUID) -> None:
    if not principal.has(Permission.APIKEY_MANAGE, organization_id):
        raise PermissionDeniedError("Missing permission: apikey:manage")


async def create_key(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    organization_id: uuid.UUID,
    name: str,
    scopes: list[str],
    is_synthetic: bool,
    rate_limit_per_minute: int,
    expires_in_days: int | None,
) -> IssuedKey:
    _require_manage(principal, organization_id)
    unknown = set(scopes) - set(SCOPES)
    if unknown or not scopes:
        raise AppError(
            f"Scopes must be a non-empty subset of {', '.join(SCOPES)}", code="invalid_scope"
        )
    plaintext, prefix, digest = _new_key(is_synthetic)
    key = ApiKey(
        id=uuid.uuid4(),
        organization_id=organization_id,
        name=name.strip(),
        prefix=prefix,
        secret_hash=digest,
        scopes=sorted(set(scopes)),
        is_synthetic=is_synthetic,
        rate_limit_per_minute=rate_limit_per_minute,
        created_by=principal.user_id,
        expires_at=datetime.now(UTC) + timedelta(days=expires_in_days) if expires_in_days else None,
    )
    session.add(key)
    record(
        session,
        ctx,
        action="apikey.created",
        organization_id=organization_id,
        resource_type="api_key",
        resource_id=key.id,
        metadata={"prefix": prefix, "scopes": key.scopes, "synthetic": is_synthetic},
    )
    await session.commit()
    return IssuedKey(key, plaintext)


async def list_keys(
    session: AsyncSession, principal: Principal, *, organization_id: uuid.UUID | None
) -> Sequence[ApiKey]:
    scope = principal.scope(Permission.APIKEY_MANAGE)
    if scope.is_empty:
        raise PermissionDeniedError("Missing permission: apikey:manage")
    stmt = select(ApiKey).order_by(ApiKey.created_at.desc()).limit(500)
    org_filter = scope.as_filter()
    if org_filter is not None:
        stmt = stmt.where(ApiKey.organization_id.in_(org_filter))
    if organization_id is not None:
        stmt = stmt.where(ApiKey.organization_id == organization_id)
    return (await session.scalars(stmt)).all()


async def _get(session: AsyncSession, principal: Principal, key_id: uuid.UUID) -> ApiKey:
    key = await session.get(ApiKey, key_id, with_for_update=True)
    if key is None or not principal.has(Permission.APIKEY_MANAGE, key.organization_id):
        raise NotFoundError("API key not found")
    return key


async def revoke_key(
    session: AsyncSession, ctx: AuditContext, principal: Principal, *, key_id: uuid.UUID
) -> ApiKey:
    key = await _get(session, principal, key_id)
    if key.revoked_at is not None:
        raise ConflictError("API key already revoked")
    key.revoked_at = datetime.now(UTC)
    key.revoked_by = principal.user_id
    record(
        session,
        ctx,
        action="apikey.revoked",
        organization_id=key.organization_id,
        resource_type="api_key",
        resource_id=key.id,
        metadata={"prefix": key.prefix},
    )
    await session.commit()
    return key


async def rotate_key(
    session: AsyncSession, ctx: AuditContext, principal: Principal, *, key_id: uuid.UUID
) -> IssuedKey:
    """Issue a replacement with the same settings; the old key keeps working for 24 h."""
    old = await _get(session, principal, key_id)
    if old.revoked_at is not None:
        raise ConflictError("Revoked keys cannot be rotated")
    plaintext, prefix, digest = _new_key(old.is_synthetic)
    new = ApiKey(
        id=uuid.uuid4(),
        organization_id=old.organization_id,
        name=old.name,
        prefix=prefix,
        secret_hash=digest,
        scopes=old.scopes,
        is_synthetic=old.is_synthetic,
        rate_limit_per_minute=old.rate_limit_per_minute,
        created_by=principal.user_id,
        expires_at=old.expires_at,
        rotated_from_id=old.id,
    )
    grace = datetime.now(UTC) + ROTATION_GRACE
    old.expires_at = min(old.expires_at, grace) if old.expires_at else grace
    session.add(new)
    record(
        session,
        ctx,
        action="apikey.rotated",
        organization_id=old.organization_id,
        resource_type="api_key",
        resource_id=new.id,
        metadata={"old_prefix": old.prefix, "new_prefix": prefix},
    )
    await session.commit()
    return IssuedKey(new, plaintext)


class InvalidApiKeyError(AppError):
    status_code = 401
    code = "invalid_api_key"


async def authenticate(session: AsyncSession, presented: str) -> ApiKey:
    """Constant-time check of a presented key. Unknown, revoked and expired keys look the
    same to the caller."""
    parts = presented.split("_")
    if len(parts) < 4 or parts[0] != "ei" or parts[1] not in ("live", "syn"):
        raise InvalidApiKeyError("Invalid API key")
    key = await session.scalar(select(ApiKey).where(ApiKey.prefix == parts[2]))
    expected = key.secret_hash if key else _hash("x")
    valid = hmac.compare_digest(expected, _hash(presented))
    now = datetime.now(UTC)
    if (
        key is None
        or not valid
        or key.revoked_at is not None
        or (key.expires_at is not None and key.expires_at <= now)
        or (parts[1] == "syn") != key.is_synthetic
    ):
        raise InvalidApiKeyError("Invalid API key")
    return key


class UsageBuffer:
    """In-memory request counters flushed to PostgreSQL in batches.

    Recording must not open a database session on the request path: the request's own
    session is still checked out, and doing so exhausts the pool under load.
    """

    def __init__(self) -> None:
        self._counts: dict[tuple[uuid.UUID, date, str, str], list[int]] = {}
        self._last_used: dict[uuid.UUID, datetime] = {}

    def add(self, *, key_id: uuid.UUID, endpoint: str, status_code: int, latency_ms: int) -> None:
        bucket = (key_id, date.today(), endpoint, f"{status_code // 100}xx")
        entry = self._counts.setdefault(bucket, [0, 0])
        entry[0] += 1
        entry[1] += latency_ms
        self._last_used[key_id] = datetime.now(UTC)

    async def flush(self, sessionmaker: async_sessionmaker[AsyncSession]) -> int:
        counts, self._counts = self._counts, {}
        last_used, self._last_used = self._last_used, {}
        if not counts:
            return 0
        async with sessionmaker() as session:
            for (key_id, day, endpoint, status_class), (requests, latency) in counts.items():
                stmt = insert(ApiUsageDaily).values(
                    api_key_id=key_id,
                    day=day,
                    endpoint=endpoint,
                    status_class=status_class,
                    requests=requests,
                    total_latency_ms=latency,
                )
                await session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["api_key_id", "day", "endpoint", "status_class"],
                        set_={
                            "requests": ApiUsageDaily.requests + requests,
                            "total_latency_ms": ApiUsageDaily.total_latency_ms + latency,
                        },
                    )
                )
            for key_id, when in last_used.items():
                await session.execute(
                    update(ApiKey).where(ApiKey.id == key_id).values(last_used_at=when)
                )
            await session.commit()
        return len(counts)


async def usage(
    session: AsyncSession, principal: Principal, *, key_id: uuid.UUID, days: int
) -> Sequence[ApiUsageDaily]:
    key = await session.get(ApiKey, key_id)
    if key is None or not principal.has(Permission.APIKEY_MANAGE, key.organization_id):
        raise NotFoundError("API key not found")
    since = date.today() - timedelta(days=days)
    stmt = (
        select(ApiUsageDaily)
        .where(ApiUsageDaily.api_key_id == key.id, ApiUsageDaily.day >= since)
        .order_by(ApiUsageDaily.day, ApiUsageDaily.endpoint)
    )
    return (await session.scalars(stmt)).all()
