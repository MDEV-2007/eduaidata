from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pyotp
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.modules.identity.models import User, UserSession
from eduintel.modules.identity.rbac import Role

from .conftest import LoginAs, MakeUser

LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"


async def test_login_sets_httponly_cookies_and_me_works(
    anon: AsyncClient, make_user: MakeUser, login_as: LoginAs
) -> None:
    user = await make_user((Role.RESEARCHER, None))
    response = await anon.post(LOGIN, json={"email": user.email.upper(), "password": user.password})
    assert response.status_code == 200
    cookies = response.headers.get_list("set-cookie")
    assert any(c.startswith("ei_access=") and "HttpOnly" in c for c in cookies)
    assert any(c.startswith("ei_refresh=") and "Path=/api/v1/auth" in c for c in cookies)
    assert "access_token" not in response.text  # tokens never in body

    client = await login_as(user)
    me = (await client.get(ME)).json()
    assert me["user"]["email"] == user.email
    assert "gold:read" in me["permissions"]
    assert "password_hash" not in str(me)


async def test_unauthenticated_requests_are_rejected(anon: AsyncClient) -> None:
    assert (await anon.get(ME)).status_code == 401
    bad = await anon.get(ME, headers={"Authorization": "Bearer not-a-jwt"})
    assert bad.status_code == 401


async def test_wrong_password_and_unknown_user_look_identical(
    anon: AsyncClient, make_user: MakeUser
) -> None:
    user = await make_user((Role.RESEARCHER, None))
    wrong = await anon.post(LOGIN, json={"email": user.email, "password": "nope-nope-nope"})
    unknown = await anon.post(LOGIN, json={"email": "ghost@example.com", "password": "x"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]


async def test_inactive_user_cannot_login(anon: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user((Role.RESEARCHER, None), active=False)
    response = await anon.post(LOGIN, json={"email": user.email, "password": user.password})
    assert response.status_code == 401


async def test_lockout_after_max_failed_attempts(anon: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user((Role.RESEARCHER, None))
    for _ in range(3):  # settings.login_max_failed_attempts == 3 in tests
        await anon.post(LOGIN, json={"email": user.email, "password": "wrong-password"})
    locked = await anon.post(LOGIN, json={"email": user.email, "password": user.password})
    assert locked.status_code == 401


async def test_refresh_rotates_and_reuse_revokes_session(
    anon: AsyncClient, make_user: MakeUser, login_as: LoginAs, session: AsyncSession
) -> None:
    user = await make_user((Role.RESEARCHER, None))
    client = await login_as(user)
    old_refresh = client.cookies.get("ei_refresh")
    assert old_refresh

    rotated = await client.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200
    assert client.cookies.get("ei_refresh") != old_refresh
    assert (await client.get(ME)).status_code == 200

    # Past the parallel-refresh grace, replaying a rotated-out token revokes the session.
    await session.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id)
        .values(rotated_at=datetime.now(UTC) - timedelta(minutes=1))
    )
    await session.commit()
    replay = await anon.post("/api/v1/auth/refresh", cookies={"ei_refresh": old_refresh})
    assert replay.status_code == 401
    assert (await client.get(ME)).status_code == 401


async def test_logout_revokes_access_token_immediately(
    make_user: MakeUser, login_as: LoginAs
) -> None:
    user = await make_user((Role.RESEARCHER, None))
    client = await login_as(user)
    access = client.cookies.get("ei_access")
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    reuse = await client.get(ME, headers={"Authorization": f"Bearer {access}"})
    assert reuse.status_code == 401


async def test_mfa_login_requires_otp(anon: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user((Role.PLATFORM_ADMIN, None), mfa=True)
    missing = await anon.post(LOGIN, json={"email": user.email, "password": user.password})
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "mfa_required"
    bad = await anon.post(
        LOGIN, json={"email": user.email, "password": user.password, "otp": "000000"}
    )
    assert bad.status_code == 401
    ok = await anon.post(
        LOGIN, json={"email": user.email, "password": user.password, "otp": user.otp()}
    )
    assert ok.status_code == 200


async def test_privileged_user_must_enroll_mfa_before_permissions_apply(
    make_user: MakeUser, login_as: LoginAs
) -> None:
    user = await make_user((Role.PLATFORM_ADMIN, None))
    client = await login_as(user)
    me = (await client.get(ME)).json()
    assert me["mfa_enrollment_required"] is True
    assert me["permissions"] == []
    denied = await client.post("/api/v1/organizations", json={"name": "Acme", "slug": "acme-x1"})
    assert denied.status_code == 403

    uri = (await client.post("/api/v1/auth/mfa/setup")).json()["provisioning_uri"]
    secret = pyotp.parse_uri(uri).secret
    enabled = await client.post("/api/v1/auth/mfa/enable", json={"otp": pyotp.TOTP(secret).now()})
    assert enabled.status_code == 200

    me = (await client.get(ME)).json()
    assert me["mfa_enrollment_required"] is False
    assert "org:manage" in me["permissions"]


async def test_change_password_revokes_other_sessions(
    make_user: MakeUser, login_as: LoginAs
) -> None:
    user = await make_user((Role.RESEARCHER, None))
    first = await login_as(user)
    second = await login_as(user)
    response = await first.post(
        "/api/v1/auth/password",
        json={"current_password": user.password, "new_password": "another-long-password-1"},
    )
    assert response.status_code == 204
    assert (await first.get(ME)).status_code == 200
    assert (await second.get(ME)).status_code == 401


async def test_totp_code_cannot_be_replayed(anon: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user((Role.PLATFORM_ADMIN, None), mfa=True)
    code = user.otp()
    body = {"email": user.email, "password": user.password, "otp": code}
    assert (await anon.post(LOGIN, json=body)).status_code == 200
    replay = await anon.post(LOGIN, json=body)
    assert replay.status_code == 401


async def test_mfa_secret_is_encrypted_at_rest(
    make_user: MakeUser, login_as: LoginAs, session: AsyncSession
) -> None:
    user = await make_user((Role.PLATFORM_ADMIN, None))
    client = await login_as(user)
    uri = (await client.post("/api/v1/auth/mfa/setup")).json()["provisioning_uri"]
    stored = await session.scalar(select(User.mfa_secret).where(User.id == user.id))
    assert stored is not None and stored.startswith("enc:v1:")
    assert pyotp.parse_uri(uri).secret not in stored


async def test_parallel_refresh_does_not_kill_the_session(
    anon: AsyncClient, make_user: MakeUser, login_as: LoginAs
) -> None:
    user = await make_user((Role.RESEARCHER, None))
    client = await login_as(user)
    token = client.cookies.get("ei_refresh")
    assert (await client.post("/api/v1/auth/refresh")).status_code == 200
    # The second tab presents the same (now rotated-out) token a moment later.
    late = await anon.post("/api/v1/auth/refresh", cookies={"ei_refresh": token})
    assert late.status_code == 401
    assert (await client.get(ME)).status_code == 200  # session survives
