"""Desktop status, job history and event endpoints (desktop Phase 1). Synthetic only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete

from eduintel.core.db import Database
from eduintel.modules.identity.rbac import Role
from eduintel.modules.jobs import service as jobs
from eduintel.modules.jobs.models import RunStatus, RunTrigger, WorkerHeartbeat

from .conftest import LoginAs, MakeUser
from .test_data_platform import MakeOrg


async def test_desktop_endpoints_require_platform_admin(
    make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    analyst = await login_as(await make_user((Role.DATA_ANALYST, await make_org())))
    for path in ("/api/v1/desktop/status", "/api/v1/desktop/jobs", "/api/v1/desktop/events"):
        assert (await analyst.get(path)).status_code == 403


async def test_status_reports_real_state_without_secrets(
    db: Database, make_user: MakeUser, login_as: LoginAs
) -> None:
    admin = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    async with db.sessionmaker() as s:
        await s.execute(delete(WorkerHeartbeat))
        await s.commit()

    body = (await admin.get("/api/v1/desktop/status")).json()
    assert body["services"]["postgres"]["healthy"] is True
    assert body["worker"]["state"] == "unknown"
    assert body["sync"]["configured"] is False and body["sync"]["real_data_approved"] is False
    assert body["sync"]["mode"] == "not_configured"
    assert body["sync"]["export"] == {
        "host": None,
        "key_configured": False,
        "contract_versions": {},
    }
    assert "secret" not in str(body).lower() and "password" not in str(body).lower()

    worker_id = f"w:{uuid.uuid4().hex[:8]}"
    await jobs.worker_beat(
        db.sessionmaker, worker_id, hostname="pc", version="test", started_at=datetime.now(UTC)
    )
    run_id = await jobs.start_run(
        db.sessionmaker, f"k_{uuid.uuid4().hex[:8]}", RunTrigger.MANUAL, worker_id=worker_id
    )
    body = (await admin.get("/api/v1/desktop/status")).json()
    assert body["worker"]["state"] == "running" and body["worker"]["active_jobs"] == 0
    assert str(run_id) in [r["id"] for r in body["jobs"]["active"]]

    await jobs.finish_run(db.sessionmaker, run_id, RunStatus.FAILED, error="synthetic failure")
    async with db.sessionmaker() as s:
        beat = await s.get(WorkerHeartbeat, worker_id)
        assert beat is not None
        beat.last_seen_at = datetime.now(UTC) - timedelta(minutes=10)
        await s.commit()
    body = (await admin.get("/api/v1/desktop/status")).json()
    assert body["worker"]["state"] == "unresponsive"
    assert body["jobs"]["last_failure"]["id"] == str(run_id)
    assert body["jobs"]["last_failure"]["error_message"] == "synthetic failure"


async def test_jobs_and_events_filtering_and_paging(
    db: Database, make_user: MakeUser, login_as: LoginAs
) -> None:
    admin = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    kind = f"k_{uuid.uuid4().hex[:8]}"
    for status in (RunStatus.SUCCEEDED, RunStatus.FAILED):
        run_id = await jobs.start_run(db.sessionmaker, kind, RunTrigger.MANUAL)
        await jobs.finish_run(
            db.sessionmaker, run_id, status, error="x" if status is RunStatus.FAILED else None
        )

    items = (await admin.get("/api/v1/desktop/jobs", params={"kind": kind})).json()["items"]
    assert [i["status"] for i in items] == ["failed", "succeeded"]
    failed = (
        await admin.get("/api/v1/desktop/jobs", params={"kind": kind, "status": "failed"})
    ).json()["items"]
    assert len(failed) == 1
    assert (await admin.get("/api/v1/desktop/jobs", params={"status": "bogus"})).status_code == 422

    page = (
        await admin.get("/api/v1/desktop/events", params={"component": kind, "limit": 3})
    ).json()
    assert len(page["items"]) == 3 and page["next_before_id"] is not None
    rest = (
        await admin.get(
            "/api/v1/desktop/events",
            params={"component": kind, "before_id": page["next_before_id"]},
        )
    ).json()
    assert len(rest["items"]) == 1 and rest["next_before_id"] is None
    errors = (
        await admin.get("/api/v1/desktop/events", params={"component": kind, "level": "error"})
    ).json()["items"]
    assert [e["event"] for e in errors] == ["run.failed"]
    search = (
        await admin.get("/api/v1/desktop/events", params={"component": kind, "q": "succ%"})
    ).json()["items"]
    assert search == []  # wildcard is escaped, not interpreted
    assert (await admin.get("/api/v1/desktop/events", params={"level": "x"})).status_code == 422


async def test_sync_states_show_cursor_preview_and_contract(
    db: Database, make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    from eduintel.modules.sync.models import SyncState  # noqa: PLC0415

    from .test_data_platform import ATTEMPTS_YAML, _contract, _source  # noqa: PLC0415

    admin = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    source_id = await _source(admin, await make_org())
    contract = await _contract(admin, source_id, ATTEMPTS_YAML)
    assert (await admin.post(f"/api/v1/contracts/{contract['id']}/approve")).status_code == 200
    async with db.sessionmaker() as s:
        s.add(
            SyncState(
                source_id=uuid.UUID(source_id),
                dataset="assessment_attempts",
                cursor="c" * 40,
                records_synced=12,
            )
        )
        await s.commit()
    items = (await admin.get("/api/v1/desktop/sync-states")).json()["items"]
    row = next(
        i for i in items if i["records_synced"] == 12 and i["dataset"] == "assessment_attempts"
    )
    assert row["cursor"] == "c" * 12 + "…" and row["pending"] is False
    assert row["contract_version"] == contract["version"] and row["is_synthetic"] is True
    status = (await admin.get("/api/v1/desktop/status")).json()
    assert status["storage"] == {"object_store": "local", "event_retention_days": 30}
    # Overview totals cover the configured eduexport source only (none here): the synthetic
    # checkpoint above must not be reported as records of the sync source.
    assert status["sync"]["source"] is None and status["sync"]["records_synced"] == 0


async def test_job_detail_derives_step_progress(
    db: Database, make_user: MakeUser, login_as: LoginAs
) -> None:
    admin = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    kind = f"k_{uuid.uuid4().hex[:8]}"
    run_id = await jobs.start_run(db.sessionmaker, kind, RunTrigger.MANUAL)

    async def event(name: str, **details: object) -> None:
        await jobs.record_event(db.sessionmaker, "info", kind, name, run_id=run_id, details=details)

    await event("sync.step.started", step="labels")
    await event("sync.step.finished", step="labels", records=4, batches=1, complete=True)
    await event("sync.step.started", step="assessment_attempts")
    await event("sync.batch", step="assessment_attempts", batches=2, records=900)

    body = (await admin.get(f"/api/v1/desktop/jobs/{run_id}")).json()
    assert body["run"]["status"] == "running"
    progress = body["progress"]
    assert [(s["step"], s["state"]) for s in progress["steps"]] == [
        ("labels", "done"),
        ("assessment_attempts", "running"),
    ]
    assert progress["current_step"] == "assessment_attempts" and progress["records"] == 904
    assert body["events"][0]["event"] == "run.started"  # oldest first

    await jobs.finish_run(db.sessionmaker, run_id, RunStatus.INTERRUPTED, error="cancelled")
    ended = (await admin.get(f"/api/v1/desktop/jobs/{run_id}")).json()["progress"]
    assert ended["steps"][1]["state"] == "stopped" and ended["current_step"] is None

    assert (await admin.get(f"/api/v1/desktop/jobs/{uuid.uuid4()}")).status_code == 404
    assert (await admin.get("/api/v1/desktop/jobs/not-a-uuid")).status_code == 422


def test_sync_mode_never_reports_a_real_source_as_approved_without_the_flag() -> None:
    from eduintel.core.config import Settings  # noqa: PLC0415
    from eduintel.modules.data_sources.models import DataSource  # noqa: PLC0415
    from eduintel.modules.desktop.service import sync_mode  # noqa: PLC0415

    base = {"jwt_secret": "x" * 40, "database_url": "postgresql+asyncpg://u:p@h/d"}
    configured = {
        **base,
        "eduexport_url": "https://source.example",
        "eduexport_key_id": "k",
        "eduexport_secret": "s" * 40,
        "eduexport_source_id": str(uuid.uuid4()),
    }
    real, synthetic = DataSource(is_synthetic=False), DataSource(is_synthetic=True)
    assert sync_mode(Settings(**base), None) == "not_configured"
    assert sync_mode(Settings(**base), real) == "not_configured"
    assert sync_mode(Settings(**configured), synthetic) == "synthetic"
    assert sync_mode(Settings(**configured), real) == "real_not_approved"
    approved = Settings(**configured, eduexport_real_data_approved=True)
    assert sync_mode(approved, real) == "real_approved"
