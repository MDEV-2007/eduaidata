from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status

from eduintel.api.deps import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    AnonymousContextDep,
    PrincipalDep,
    SessionDep,
    SettingsDep,
    UserContextDep,
)
from eduintel.core.config import Settings
from eduintel.core.errors import NotAuthenticatedError
from eduintel.modules.identity import service
from eduintel.modules.identity.models import User
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.schemas import (
    LoginRequest,
    MeOut,
    MfaEnableRequest,
    MfaSetupOut,
    PasswordChangeRequest,
    RoleAssignRequest,
    RoleGrantOut,
    SessionOut,
    UserCreateRequest,
    UserOut,
)

REFRESH_PATH = "/api/v1/auth"

auth_router = APIRouter(prefix="/auth", tags=["auth"])
users_router = APIRouter(prefix="/users", tags=["users"])


def _set_access_cookie(response: Response, settings: Settings, token: str, exp: datetime) -> None:
    response.set_cookie(
        ACCESS_COOKIE,
        token,
        max_age=settings.access_token_ttl_seconds,
        expires=exp,
        path="/",
        domain=settings.cookie_domain,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _set_session_cookies(
    response: Response, settings: Settings, tokens: service.IssuedTokens
) -> None:
    _set_access_cookie(response, settings, tokens.access_token, tokens.access_expires_at)
    response.set_cookie(
        REFRESH_COOKIE,
        tokens.refresh_token,
        max_age=settings.refresh_token_ttl_seconds,
        expires=tokens.refresh_expires_at,
        path=REFRESH_PATH,
        domain=settings.cookie_domain,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _clear_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/", domain=settings.cookie_domain)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH, domain=settings.cookie_domain)


def _me(user: User, principal: Principal) -> MeOut:
    return MeOut(
        user=UserOut.model_validate(user),
        permissions=sorted(p.value for p in principal.permissions()),
        mfa_verified=principal.mfa_verified,
        mfa_enrollment_required=principal.mfa_enrollment_required,
    )


@auth_router.post("/login", response_model=SessionOut)
async def login(
    body: LoginRequest,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    ctx: AnonymousContextDep,
) -> SessionOut:
    result = await service.login(
        session, settings, ctx, email=body.email, password=body.password, otp=body.otp
    )
    _set_session_cookies(response, settings, result.tokens)
    return SessionOut(access_expires_at=result.tokens.access_expires_at)


@auth_router.post("/refresh", response_model=SessionOut)
async def refresh(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    ctx: AnonymousContextDep,
) -> SessionOut:
    token = request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise NotAuthenticatedError("Session expired")
    try:
        tokens = await service.refresh_session(session, settings, ctx, refresh_token=token)
    except NotAuthenticatedError:
        _clear_cookies(response, settings)
        raise
    _set_session_cookies(response, settings, tokens)
    return SessionOut(access_expires_at=tokens.access_expires_at)


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> None:
    await service.logout(session, ctx, session_id=principal.session_id)
    _clear_cookies(response, settings)


@auth_router.get("/me", response_model=MeOut)
async def me(session: SessionDep, principal: PrincipalDep) -> MeOut:
    user = await session.get(User, principal.user_id)
    if user is None:
        raise NotAuthenticatedError("Authentication required")
    return _me(user, principal)


@auth_router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeRequest, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> None:
    await service.change_password(
        session,
        ctx,
        principal,
        current_password=body.current_password,
        new_password=body.new_password,
    )


@auth_router.post("/mfa/setup", response_model=MfaSetupOut)
async def mfa_setup(
    session: SessionDep, settings: SettingsDep, principal: PrincipalDep, ctx: UserContextDep
) -> MfaSetupOut:
    uri = await service.mfa_setup(session, settings, ctx, principal)
    return MfaSetupOut(provisioning_uri=uri)


@auth_router.post("/mfa/enable", response_model=SessionOut)
async def mfa_enable(
    body: MfaEnableRequest,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> SessionOut:
    token, exp = await service.mfa_enable(session, settings, ctx, principal, otp=body.otp)
    _set_access_cookie(response, settings, token, exp)
    return SessionOut(access_expires_at=exp)


@users_router.get("", response_model=list[UserOut])
async def list_users(
    session: SessionDep,
    principal: PrincipalDep,
    organization_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[UserOut]:
    users = await service.list_users(
        session, principal, organization_id=organization_id, limit=limit, offset=offset
    )
    return [UserOut.model_validate(u) for u in users]


@users_router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreateRequest, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> UserOut:
    user = await service.create_user(
        session,
        ctx,
        principal,
        email=body.email,
        display_name=body.display_name,
        password=body.password,
        role=body.role,
        organization_id=body.organization_id,
    )
    return UserOut.model_validate(user)


@users_router.post(
    "/{user_id}/roles", response_model=RoleGrantOut, status_code=status.HTTP_201_CREATED
)
async def assign_role(
    user_id: uuid.UUID,
    body: RoleAssignRequest,
    session: SessionDep,
    principal: PrincipalDep,
    ctx: UserContextDep,
) -> RoleGrantOut:
    assignment = await service.assign_role(
        session,
        ctx,
        principal,
        user_id=user_id,
        role=body.role,
        organization_id=body.organization_id,
    )
    return RoleGrantOut.model_validate(assignment)


@users_router.delete("/roles/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_role(
    assignment_id: uuid.UUID, session: SessionDep, principal: PrincipalDep, ctx: UserContextDep
) -> None:
    await service.revoke_role(session, ctx, principal, assignment_id=assignment_id)
