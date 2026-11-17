"""FastAPI dependencies: settings, DB session, request context, authentication."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core.config import Settings
from eduintel.core.errors import NotAuthenticatedError
from eduintel.core.security import decode_access_token
from eduintel.modules.audit.service import ActorType, AuditContext
from eduintel.modules.identity import service as identity_service
from eduintel.modules.identity.models import User
from eduintel.modules.identity.principal import Grant, Principal
from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.queue import JobQueue
from eduintel.modules.ingestion.storage import ObjectStore

ACCESS_COOKIE = "ei_access"
REFRESH_COOKIE = "ei_refresh"


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.db.sessionmaker() as session:
        yield session


def get_object_store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


def get_job_queue(request: Request) -> JobQueue:
    queue: JobQueue = request.app.state.job_queue
    return queue


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
ObjectStoreDep = Annotated[ObjectStore, Depends(get_object_store)]
JobQueueDep = Annotated[JobQueue, Depends(get_job_queue)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]


def _ip_hash(request: Request, settings: Settings) -> str | None:
    if request.client is None:
        return None
    key = settings.jwt_secret.get_secret_value().encode()
    return hmac.new(key, request.client.host.encode(), hashlib.sha256).hexdigest()


def _bearer_or_cookie(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    if scheme.lower() == "bearer" and value:
        return value.strip()
    return request.cookies.get(ACCESS_COOKIE)


async def get_principal(request: Request, settings: SettingsDep, session: SessionDep) -> Principal:
    token = _bearer_or_cookie(request)
    if not token:
        raise NotAuthenticatedError("Authentication required")
    claims = decode_access_token(
        token, secret=settings.jwt_secret.get_secret_value(), issuer=settings.jwt_issuer
    )
    if claims is None:
        raise NotAuthenticatedError("Invalid or expired token")
    user = await session.get(User, claims.user_id)
    if user is None or not user.is_active:
        raise NotAuthenticatedError("Invalid or expired token")
    if await identity_service.get_active_session(session, claims.session_id, user.id) is None:
        raise NotAuthenticatedError("Session revoked")
    principal = Principal(
        user_id=user.id,
        session_id=claims.session_id,
        email=user.email,
        mfa_enabled=user.mfa_enabled,
        mfa_verified=claims.mfa,
        grants=tuple(Grant(Role(a.role), a.organization_id) for a in user.role_assignments),
        require_mfa_for_privileged=settings.require_mfa_for_privileged,
    )
    request.state.principal = principal
    return principal


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def _context(request: Request, settings: Settings, principal: Principal | None) -> AuditContext:
    return AuditContext(
        actor_type=ActorType.USER if principal else ActorType.ANONYMOUS,
        actor_id=principal.user_id if principal else None,
        ip_hash=_ip_hash(request, settings),
        request_id=getattr(request.state, "request_id", None),
    )


def anonymous_context(request: Request, settings: SettingsDep) -> AuditContext:
    return _context(request, settings, None)


def user_context(request: Request, settings: SettingsDep, principal: PrincipalDep) -> AuditContext:
    return _context(request, settings, principal)


AnonymousContextDep = Annotated[AuditContext, Depends(anonymous_context)]
UserContextDep = Annotated[AuditContext, Depends(user_context)]
