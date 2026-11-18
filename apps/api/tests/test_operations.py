"""Backup and storage dashboard endpoint."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from eduintel.core.config import Settings
from eduintel.modules.identity.rbac import Role

from .conftest import LoginAs, MakeUser
from .test_data_platform import MakeOrg, ch  # noqa: F401  (fixtures)


async def test_storage_dashboard(
    settings: Settings,
    make_user: MakeUser,
    login_as: LoginAs,
    make_org: MakeOrg,
    ch: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    body = (await admin.get("/api/v1/operations/storage")).json()
    assert body["databases"]["postgres"]["healthy"] is True
    assert body["backup"] is None and body["backup_status_stale"] is True

    snapshot = tmp_path / "status.json"
    snapshot.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(), "history": []}))
    monkeypatch.setattr(settings, "backup_status_file", str(snapshot))
    fresh = (await admin.get("/api/v1/operations/storage")).json()
    assert fresh["backup"]["history"] == [] and fresh["backup_status_stale"] is False

    analyst = await login_as(await make_user((Role.DATA_ANALYST, await make_org())))
    assert (await analyst.get("/api/v1/operations/storage")).status_code == 403
