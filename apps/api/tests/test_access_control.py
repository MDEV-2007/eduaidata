"""Authorization, tenant isolation and IDOR tests."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.modules.identity.rbac import Role

from .conftest import LoginAs, MakeUser

MakeOrg = Callable[[], Awaitable[uuid.UUID]]
ORGS = "/api/v1/organizations"
USERS = "/api/v1/users"


async def test_platform_admin_creates_org_org_admin_cannot(
    make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    admin = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    slug = f"acme-{uuid.uuid4().hex[:8]}"
    created = await admin.post(ORGS, json={"name": "Acme School", "slug": slug})
    assert created.status_code == 201
    assert (await admin.post(ORGS, json={"name": "Dup", "slug": slug})).status_code == 409

    org_id = await make_org()
    org_admin = await login_as(await make_user((Role.ORGANIZATION_ADMIN, org_id)))
    denied = await org_admin.post(ORGS, json={"name": "Xyz", "slug": f"x-{uuid.uuid4().hex[:8]}"})
    assert denied.status_code == 403


async def test_org_admin_sees_only_own_organization(
    make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    org_a, org_b = await make_org(), await make_org()
    client = await login_as(await make_user((Role.ORGANIZATION_ADMIN, org_a)))

    listed = [o["id"] for o in (await client.get(ORGS)).json()]
    assert listed == [str(org_a)]
    assert (await client.get(f"{ORGS}/{org_a}")).status_code == 200
    # IDOR: another tenant's ID is indistinguishable from a missing one.
    assert (await client.get(f"{ORGS}/{org_b}")).status_code == 404
    assert (await client.get(f"{ORGS}/{uuid.uuid4()}")).status_code == 404
    assert (await client.patch(f"{ORGS}/{org_b}", json={"name": "Hijacked"})).status_code == 404


async def test_org_admin_can_rename_but_not_deactivate(
    make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    org = await make_org()
    client = await login_as(await make_user((Role.ORGANIZATION_ADMIN, org)))
    assert (await client.patch(f"{ORGS}/{org}", json={"name": "Renamed"})).json()[
        "name"
    ] == "Renamed"
    assert (await client.patch(f"{ORGS}/{org}", json={"is_active": False})).status_code == 403


async def test_analyst_cannot_manage_users(
    make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    org = await make_org()
    client = await login_as(await make_user((Role.DATA_ANALYST, org)))
    assert (await client.get(USERS)).status_code == 403
    body = {
        "email": f"n-{uuid.uuid4().hex[:8]}@example.com",
        "display_name": "N",
        "password": "long-enough-password",
        "role": "data_analyst",
        "organization_id": str(org),
    }
    assert (await client.post(USERS, json=body)).status_code == 403


async def test_org_admin_user_management_is_scoped(
    make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    org_a, org_b = await make_org(), await make_org()
    client = await login_as(await make_user((Role.ORGANIZATION_ADMIN, org_a)))

    def body(role: str, org: uuid.UUID | None) -> dict[str, object]:
        return {
            "email": f"n-{uuid.uuid4().hex[:8]}@example.com",
            "display_name": "New",
            "password": "long-enough-password",
            "role": role,
            "organization_id": str(org) if org else None,
        }

    assert (await client.post(USERS, json=body("data_analyst", org_a))).status_code == 201
    assert (await client.post(USERS, json=body("data_analyst", org_b))).status_code == 403
    assert (await client.post(USERS, json=body("data_engineer", org_a))).status_code == 403
    assert (await client.post(USERS, json=body("platform_admin", None))).status_code == 403

    outsider = await make_user((Role.RESEARCHER, org_b))
    pulled = await client.post(
        f"{USERS}/{outsider.id}/roles", json={"role": "researcher", "organization_id": str(org_a)}
    )
    assert pulled.status_code == 404  # cannot pull users from other tenants

    listed = await client.get(USERS)
    assert listed.status_code == 200
    assert str(outsider.id) not in {u["id"] for u in listed.json()}
    assert (await client.get(USERS, params={"organization_id": str(org_b)})).status_code == 404


async def test_platform_admin_cannot_escalate_to_super_admin(
    make_user: MakeUser, login_as: LoginAs
) -> None:
    admin_user = await make_user((Role.PLATFORM_ADMIN, None), mfa=True)
    client = await login_as(admin_user)
    response = await client.post(
        f"{USERS}/{admin_user.id}/roles", json={"role": "super_admin", "organization_id": None}
    )
    assert response.status_code == 403


async def test_last_super_admin_cannot_be_revoked(
    make_user: MakeUser, login_as: LoginAs, session: AsyncSession
) -> None:
    # Ensure this user is the only super admin in the test database.
    await session.execute(text("DELETE FROM role_assignments WHERE role = 'super_admin'"))
    await session.commit()
    sa = await make_user((Role.SUPER_ADMIN, None), mfa=True)
    client = await login_as(sa)
    me = (await client.get("/api/v1/auth/me")).json()
    assignment_id = me["user"]["role_assignments"][0]["id"]
    response = await client.delete(f"{USERS}/roles/{assignment_id}")
    assert response.status_code == 409


async def test_audit_log_is_append_only(session: AsyncSession) -> None:
    for statement in ("UPDATE audit_logs SET action = 'x'", "DELETE FROM audit_logs"):
        with pytest.raises(DBAPIError):
            await session.execute(text(statement))
        await session.rollback()


async def test_audit_log_records_and_is_scoped(
    make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    org_a, org_b = await make_org(), await make_org()
    admin_a = await login_as(await make_user((Role.ORGANIZATION_ADMIN, org_a)))
    admin_b = await login_as(await make_user((Role.ORGANIZATION_ADMIN, org_b)))
    await admin_b.patch(f"{ORGS}/{org_b}", json={"name": "B renamed"})
    await admin_a.patch(f"{ORGS}/{org_a}", json={"name": "A renamed"})

    page = (await admin_a.get("/api/v1/audit-logs")).json()
    orgs_seen = {item["organization_id"] for item in page["items"]}
    assert orgs_seen == {str(org_a)}
    assert any(item["action"] == "organization.updated" for item in page["items"])
    forbidden = await admin_a.get("/api/v1/audit-logs", params={"organization_id": str(org_b)})
    assert forbidden.status_code == 404

    analyst = await login_as(await make_user((Role.DATA_ANALYST, org_a)))
    assert (await analyst.get("/api/v1/audit-logs")).status_code == 403
