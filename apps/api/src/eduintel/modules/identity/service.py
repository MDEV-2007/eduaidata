"""Authentication, sessions, MFA and user/role administration."""

from __future__ import annotations

import hmac
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pyotp
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.core import crypto
from eduintel.core.config import Settings
from eduintel.core.errors import (
    AppError,
    ConflictError,
    NotAuthenticatedError,
    NotFoundError,
    PermissionDeniedError,
)
from eduintel.core.security import (
    MIN_PASSWORD_LENGTH,
    create_access_token,
    hash_password,
    hash_token,
    new_opaque_token,
    password_needs_rehash,
    verify_password,
)
from eduintel.modules.audit.service import ActorType, AuditContext, Outcome, record
from eduintel.modules.identity.models import RoleAssignment, User, UserSession
from eduintel.modules.identity.principal import Principal
from eduintel.modules.identity.rbac import Permission, Role, validate_role_scope
from eduintel.modules.organizations.models import Organization

INVALID_CREDENTIALS = "Invalid email or password"


@dataclass(frozen=True, slots=True)
class IssuedTokens:
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime


@dataclass(frozen=True, slots=True)
class LoginResult:
    user: User
    tokens: IssuedTokens


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AppError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters", code="weak_password"
        )


def _now() -> datetime:
    return datetime.now(UTC)


def _access_token(
    settings: Settings, user_id: uuid.UUID, sess: UserSession
) -> tuple[str, datetime]:
    return create_access_token(
        user_id=user_id,
        session_id=sess.id,
        mfa=sess.mfa_verified,
        secret=settings.jwt_secret.get_secret_value(),
        issuer=settings.jwt_issuer,
        ttl_seconds=settings.access_token_ttl_seconds,
    )


def _issue(settings: Settings, user_id: uuid.UUID, sess: UserSession, refresh: str) -> IssuedTokens:
    access, access_exp = _access_token(settings, user_id, sess)
    return IssuedTokens(access, access_exp, refresh, sess.expires_at)


REFRESH_RACE_GRACE = timedelta(seconds=15)


def _verify_totp(secret: str | None, otp: str | None, last_step: int | None) -> int | None:
    """Return the matched TOTP time step (window +/- 1), or None. A step at or before
    ``last_step`` is rejected, so a code can be used only once."""
    if not secret or not otp or not otp.isdigit():
        return None
    totp = pyotp.TOTP(secret)
    current = int(time.time()) // totp.interval
    for step in (current - 1, current, current + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp.at(step * totp.interval), otp):
            return step
    return None


# --------------------------------------------------------------------------- auth


async def login(
    session: AsyncSession,
    settings: Settings,
    ctx: AuditContext,
    *,
    email: str,
    password: str,
    otp: str | None,
) -> LoginResult:
    email = normalize_email(email)
    now = _now()
    user = await session.scalar(select(User).where(User.email == email).with_for_update())

    def fail(reason: str, user_id: uuid.UUID | None) -> None:
        record(
            session,
            AuditContext(ActorType.ANONYMOUS, user_id, ctx.ip_hash, ctx.request_id),
            action="auth.login",
            outcome=Outcome.FAILURE,
            resource_type="user",
            resource_id=user_id,
            metadata={"reason": reason},
        )

    if user is None or not user.is_active:
        verify_password(None, password)  # equalize timing
        fail("unknown_or_inactive", user.id if user else None)
        await session.commit()
        raise NotAuthenticatedError(INVALID_CREDENTIALS)

    if user.locked_until and user.locked_until > now:
        verify_password(None, password)
        fail("locked", user.id)
        await session.commit()
        raise NotAuthenticatedError(INVALID_CREDENTIALS)

    password_ok = verify_password(user.password_hash, password)
    if password_ok and user.mfa_enabled and otp is None:
        await session.rollback()
        raise NotAuthenticatedError("One-time code required", code="mfa_required")
    otp_step = (
        _verify_totp(crypto.decrypt(settings, user.mfa_secret), otp, user.mfa_last_step)
        if user.mfa_enabled
        else None
    )
    otp_ok = not user.mfa_enabled or otp_step is not None

    if not (password_ok and otp_ok):
        user.failed_login_count += 1
        if user.failed_login_count >= settings.login_max_failed_attempts:
            user.locked_until = now + timedelta(seconds=settings.login_lockout_seconds)
            user.failed_login_count = 0
        fail("bad_password" if not password_ok else "bad_otp", user.id)
        await session.commit()
        raise NotAuthenticatedError(INVALID_CREDENTIALS)

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if otp_step is not None:
        user.mfa_last_step = otp_step
    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    refresh = new_opaque_token()
    sess = UserSession(
        id=uuid.uuid4(),
        user_id=user.id,
        refresh_token_hash=hash_token(refresh),
        mfa_verified=user.mfa_enabled,
        expires_at=now + timedelta(seconds=settings.refresh_token_ttl_seconds),
    )
    session.add(sess)
    record(
        session,
        AuditContext(ActorType.USER, user.id, ctx.ip_hash, ctx.request_id),
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        metadata={"mfa": user.mfa_enabled},
    )
    await session.commit()
    return LoginResult(user, _issue(settings, user.id, sess, refresh))


async def refresh_session(
    session: AsyncSession, settings: Settings, ctx: AuditContext, *, refresh_token: str
) -> IssuedTokens:
    token_hash = hash_token(refresh_token)
    now = _now()
    sess = await session.scalar(
        select(UserSession).where(UserSession.refresh_token_hash == token_hash).with_for_update()
    )
    if sess is None:
        reused = await session.scalar(
            select(UserSession)
            .where(UserSession.previous_token_hash == token_hash)
            .with_for_update()
        )
        if (
            reused is not None
            and reused.rotated_at is not None
            and now - reused.rotated_at < REFRESH_RACE_GRACE
        ):
            # Two tabs refreshed at once: the other request already rotated the token.
            raise NotAuthenticatedError("Session refreshed by a parallel request")
        if reused is not None and reused.revoked_at is None:
            # A rotated-out token came back: assume theft, kill the whole session.
            reused.revoked_at = now
            record(
                session,
                AuditContext(ActorType.USER, reused.user_id, ctx.ip_hash, ctx.request_id),
                action="auth.refresh_reuse_detected",
                outcome=Outcome.DENIED,
                resource_type="session",
                resource_id=reused.id,
            )
            await session.commit()
        raise NotAuthenticatedError("Session expired")

    if sess.revoked_at is not None or sess.expires_at <= now:
        raise NotAuthenticatedError("Session expired")
    user = await session.get(User, sess.user_id)
    if user is None or not user.is_active:
        sess.revoked_at = now
        await session.commit()
        raise NotAuthenticatedError("Session expired")

    new_refresh = new_opaque_token()
    sess.previous_token_hash = token_hash
    sess.refresh_token_hash = hash_token(new_refresh)
    sess.last_used_at = now
    sess.rotated_at = now
    await session.commit()
    return _issue(settings, user.id, sess, new_refresh)


async def logout(session: AsyncSession, ctx: AuditContext, *, session_id: uuid.UUID) -> None:
    sess = await session.get(UserSession, session_id)
    if sess is not None and sess.revoked_at is None:
        sess.revoked_at = _now()
        record(session, ctx, action="auth.logout", resource_type="session", resource_id=sess.id)
        await session.commit()


async def get_active_session(
    session: AsyncSession, session_id: uuid.UUID, user_id: uuid.UUID
) -> UserSession | None:
    return await session.scalar(
        select(UserSession).where(
            UserSession.id == session_id,
            UserSession.user_id == user_id,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > _now(),
        )
    )


async def change_password(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    current_password: str,
    new_password: str,
) -> None:
    user = await _get_user(session, principal.user_id)
    if not verify_password(user.password_hash, current_password):
        raise PermissionDeniedError("Current password is incorrect", code="bad_password")
    validate_password_policy(new_password)
    user.password_hash = hash_password(new_password)
    now = _now()
    others = await session.scalars(
        select(UserSession).where(
            UserSession.user_id == user.id,
            UserSession.id != principal.session_id,
            UserSession.revoked_at.is_(None),
        )
    )
    for other in others:
        other.revoked_at = now
    record(session, ctx, action="auth.password_changed", resource_type="user", resource_id=user.id)
    await session.commit()


# --------------------------------------------------------------------------- MFA


async def mfa_setup(
    session: AsyncSession, settings: Settings, ctx: AuditContext, principal: Principal
) -> str:
    user = await _get_user(session, principal.user_id)
    if user.mfa_enabled:
        raise ConflictError("MFA is already enabled", code="mfa_already_enabled")
    secret = pyotp.random_base32()
    user.mfa_secret = crypto.encrypt(settings, secret)
    user.mfa_last_step = None
    record(session, ctx, action="auth.mfa_setup_started", resource_type="user", resource_id=user.id)
    await session.commit()
    uri: str = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name=settings.mfa_issuer)
    return uri


async def mfa_enable(
    session: AsyncSession,
    settings: Settings,
    ctx: AuditContext,
    principal: Principal,
    *,
    otp: str,
) -> tuple[str, datetime]:
    user = await _get_user(session, principal.user_id)
    if user.mfa_enabled:
        raise ConflictError("MFA is already enabled", code="mfa_already_enabled")
    if not user.mfa_secret:
        raise AppError("Start MFA setup first", code="mfa_setup_required")
    step = _verify_totp(crypto.decrypt(settings, user.mfa_secret), otp, user.mfa_last_step)
    if step is None:
        raise AppError("Invalid one-time code", code="invalid_otp")
    user.mfa_last_step = step
    user.mfa_enabled_at = _now()
    sess = await session.get(UserSession, principal.session_id)
    if sess is None:
        raise NotAuthenticatedError("Session expired")
    sess.mfa_verified = True
    record(session, ctx, action="auth.mfa_enabled", resource_type="user", resource_id=user.id)
    await session.commit()
    return _access_token(settings, user.id, sess)


# --------------------------------------------------------------------------- admin


async def _get_user(session: AsyncSession, user_id: uuid.UUID) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found")
    return user


async def _ensure_organization(session: AsyncSession, organization_id: uuid.UUID | None) -> None:
    if organization_id is not None and await session.get(Organization, organization_id) is None:
        raise NotFoundError("Organization not found")


def _check_grant(principal: Principal, role: Role, organization_id: uuid.UUID | None) -> None:
    scope_error = validate_role_scope(role, has_organization=organization_id is not None)
    if scope_error:
        raise AppError(scope_error, code="invalid_role_scope")
    if not principal.can_grant(role, organization_id):
        raise PermissionDeniedError("You cannot grant this role in this scope")


async def create_user(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    email: str,
    display_name: str,
    password: str,
    role: Role,
    organization_id: uuid.UUID | None,
) -> User:
    _check_grant(principal, role, organization_id)
    await _ensure_organization(session, organization_id)
    validate_password_policy(password)
    user = User(
        id=uuid.uuid4(),
        email=normalize_email(email),
        display_name=display_name.strip(),
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
    )
    user.role_assignments.append(
        RoleAssignment(
            role=role.value, organization_id=organization_id, granted_by=principal.user_id
        )
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("A user with this email already exists") from exc
    record(
        session,
        ctx,
        action="user.created",
        organization_id=organization_id,
        resource_type="user",
        resource_id=user.id,
        metadata={"role": role.value},
    )
    await session.commit()
    return user


async def list_users(
    session: AsyncSession,
    principal: Principal,
    *,
    organization_id: uuid.UUID | None,
    limit: int,
    offset: int,
) -> Sequence[User]:
    scope = principal.scope(Permission.USER_MANAGE)
    if scope.is_empty:
        raise PermissionDeniedError("Missing permission: user:manage")
    if organization_id is not None and not scope.contains(organization_id):
        raise NotFoundError("Organization not found")

    stmt = select(User).order_by(User.created_at, User.id).limit(limit).offset(offset)
    org_filter: frozenset[uuid.UUID] | None
    org_filter = frozenset({organization_id}) if organization_id is not None else scope.as_filter()
    if org_filter is not None:
        member_ids = select(RoleAssignment.user_id).where(
            RoleAssignment.organization_id.in_(org_filter)
        )
        stmt = stmt.where(User.id.in_(member_ids))
    return (await session.scalars(stmt)).all()


async def assign_role(
    session: AsyncSession,
    ctx: AuditContext,
    principal: Principal,
    *,
    user_id: uuid.UUID,
    role: Role,
    organization_id: uuid.UUID | None,
) -> RoleAssignment:
    _check_grant(principal, role, organization_id)
    await _ensure_organization(session, organization_id)
    user = await _get_user(session, user_id)
    if not principal.has(Permission.USER_MANAGE, None):
        # Org-scoped admins may only manage users who already belong to their organization.
        member = await session.scalar(
            select(func.count())
            .select_from(RoleAssignment)
            .where(
                RoleAssignment.user_id == user.id,
                RoleAssignment.organization_id == organization_id,
            )
        )
        if not member:
            raise NotFoundError("User not found")
    assignment = RoleAssignment(
        user_id=user.id,
        role=role.value,
        organization_id=organization_id,
        granted_by=principal.user_id,
    )
    session.add(assignment)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError("Role already assigned") from exc
    record(
        session,
        ctx,
        action="role.granted",
        organization_id=organization_id,
        resource_type="user",
        resource_id=user.id,
        metadata={"role": role.value},
    )
    await session.commit()
    return assignment


async def revoke_role(
    session: AsyncSession, ctx: AuditContext, principal: Principal, *, assignment_id: uuid.UUID
) -> None:
    assignment = await session.get(RoleAssignment, assignment_id, with_for_update=True)
    if assignment is None:
        raise NotFoundError("Role assignment not found")
    role = Role(assignment.role)
    if not principal.can_grant(role, assignment.organization_id):
        raise NotFoundError("Role assignment not found")
    if role is Role.SUPER_ADMIN:
        remaining = await session.scalar(
            select(func.count())
            .select_from(RoleAssignment)
            .where(RoleAssignment.role == role.value)
        )
        if (remaining or 0) <= 1:
            raise ConflictError("Cannot remove the last super admin", code="last_super_admin")
    await session.delete(assignment)
    record(
        session,
        ctx,
        action="role.revoked",
        organization_id=assignment.organization_id,
        resource_type="user",
        resource_id=assignment.user_id,
        metadata={"role": role.value},
    )
    await session.commit()


async def bootstrap_super_admin(
    session: AsyncSession, *, email: str, display_name: str, password: str
) -> User:
    """CLI-only. Creates the first super admin; refuses if one already exists."""
    existing = await session.scalar(
        select(func.count())
        .select_from(RoleAssignment)
        .where(RoleAssignment.role == Role.SUPER_ADMIN.value)
    )
    if existing:
        raise ConflictError("A super admin already exists")
    validate_password_policy(password)
    user = User(
        id=uuid.uuid4(),
        email=normalize_email(email),
        display_name=display_name.strip(),
        password_hash=hash_password(password),
        is_active=True,
        failed_login_count=0,
    )
    user.role_assignments.append(RoleAssignment(role=Role.SUPER_ADMIN.value, organization_id=None))
    session.add(user)
    record(
        session,
        AuditContext(ActorType.SYSTEM, None, None, None),
        action="user.bootstrap_super_admin",
        resource_type="user",
        resource_id=user.id,
    )
    await session.commit()
    return user
