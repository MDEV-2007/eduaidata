"""EduAPI v1: keys, scopes, tenant binding, stricter disclosure control, limits, usage."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from eduintel.modules.api_keys.public import disclose
from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.pipeline import PipelineDeps

from .conftest import LoginAs, MakeUser
from .test_analytics import _approve_current, _import_synthetic
from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    ch,
    deps,
    platform,
)

PUBLIC = "/api/public/v1"


def test_disclosure_rounds_counts_only() -> None:
    body = disclose(
        {"data": {"attempts": 1234, "average_score": 51.37, "score_distribution": [3, 8, 12]}}
    )
    assert body == {
        "data": {"attempts": 1235, "average_score": 51.37, "score_distribution": [5, 10, 10]}
    }


async def _key(admin: AsyncClient, org: uuid.UUID, **extra: Any) -> dict[str, Any]:
    payload = {
        "organization_id": str(org),
        "name": "Partner dashboard",
        "scopes": ["analytics:read"],
        "synthetic": True,
        **extra,
    }
    response = await admin.post("/api/v1/api-keys", json=payload)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def _auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def test_public_openapi_lists_only_public_paths(anon: AsyncClient) -> None:
    schema = (await anon.get("/api/public/openapi.json")).json()
    assert schema["info"]["title"] == "EduAPI"
    assert schema["paths"] and all(p.startswith(PUBLIC) for p in schema["paths"])
    assert "ApiKey" in schema["components"]["securitySchemes"]


@pytest.mark.clickhouse
async def test_public_api_end_to_end(
    platform: Platform,
    deps: PipelineDeps,
    make_user: MakeUser,
    login_as: LoginAs,
    anon: AsyncClient,
    tmp_path: Path,
) -> None:
    org_admin = await login_as(await make_user((Role.ORGANIZATION_ADMIN, platform.org)))
    issued = await _key(org_admin, platform.org)
    key = issued["api_key"]
    assert key.startswith("ei_syn_")
    listed = (await org_admin.get("/api/v1/api-keys")).json()
    assert key not in str(listed) and "secret_hash" not in str(listed)

    assert (await anon.get(f"{PUBLIC}/overview")).status_code == 401
    assert (await anon.get(f"{PUBLIC}/overview", headers=_auth(key + "x"))).status_code == 401
    unpublished = await anon.get(f"{PUBLIC}/overview", headers=_auth(key))
    assert unpublished.json()["error"]["code"] == "no_published_version"
    assert unpublished.headers["X-RateLimit-Limit"] == "60"

    await _import_synthetic(platform, deps, tmp_path, seed=51, learners=400, months=3)
    await _approve_current(platform)
    body = (await anon.get(f"{PUBLIC}/overview", headers={"X-API-Key": key})).json()
    data = body["data"]
    assert body["organization_id"] == str(platform.org)
    assert body["synthetic"] is True
    assert body["k_threshold"] == 20
    assert body["disclosure_control"] == {"min_learners_per_cell": 20, "counts_rounded_to": 5}
    assert data["attempts"] > 0 and data["attempts"] % 5 == 0
    assert all(c % 5 == 0 for c in data["score_distribution"])
    assert "dataset_version_id" not in body
    subjects = (await anon.get(f"{PUBLIC}/subjects", headers=_auth(key))).json()["data"]
    assert {s["subject"] for s in subjects} == {"Mathematics", "Physics", "English"}

    # The internal view (k = 10) never shows fewer cells than the API (k = 20).
    internal = (
        await platform.admin.get(
            "/api/v1/analytics/overview",
            params={"organization_id": str(platform.org), "synthetic": "true"},
        )
    ).json()
    assert internal["suppression"]["suppressed"] <= body["suppression"]["suppressed"]

    # Scopes.
    assert (await anon.get(f"{PUBLIC}/datasets", headers=_auth(key))).json()["error"][
        "code"
    ] == "insufficient_scope"
    predict = await anon.post(f"{PUBLIC}/models/performance/predict", headers=_auth(key), json={})
    assert predict.status_code in (403, 422)

    # Rotation keeps the old key for a grace period; revocation is immediate.
    rotated = (await org_admin.post(f"/api/v1/api-keys/{issued['key']['id']}/rotate")).json()
    assert (
        await anon.get(f"{PUBLIC}/overview", headers=_auth(rotated["api_key"]))
    ).status_code == 200
    assert (await anon.get(f"{PUBLIC}/overview", headers=_auth(key))).status_code == 200
    await org_admin.post(f"/api/v1/api-keys/{issued['key']['id']}/revoke")
    assert (await anon.get(f"{PUBLIC}/overview", headers=_auth(key))).status_code == 401

    usage = (await org_admin.get(f"/api/v1/api-keys/{issued['key']['id']}/usage")).json()
    by_endpoint = {(u["endpoint"], u["status_class"]): u["requests"] for u in usage}
    assert by_endpoint[("/overview", "2xx")] >= 2
    assert by_endpoint[("/datasets", "4xx")] == 1


@pytest.mark.clickhouse
async def test_rate_limit_and_key_management_scope(
    platform: Platform, make_user: MakeUser, login_as: LoginAs, anon: AsyncClient, make_org: Any
) -> None:
    issued = await _key(
        platform.admin, platform.org, rate_limit_per_minute=2, scopes=["datasets:read"]
    )
    key = issued["api_key"]
    for _ in range(2):
        assert (await anon.get(f"{PUBLIC}/datasets", headers=_auth(key))).status_code == 200
    limited = await anon.get(f"{PUBLIC}/datasets", headers=_auth(key))
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"
    assert limited.headers["Retry-After"]

    other_admin = await login_as(await make_user((Role.ORGANIZATION_ADMIN, await make_org())))
    assert (
        await other_admin.post(f"/api/v1/api-keys/{issued['key']['id']}/revoke")
    ).status_code == 404
    analyst = await login_as(await make_user((Role.DATA_ANALYST, platform.org)))
    denied = await analyst.post(
        "/api/v1/api-keys",
        json={"organization_id": str(platform.org), "name": "x" * 5, "scopes": ["analytics:read"]},
    )
    assert denied.status_code == 403
