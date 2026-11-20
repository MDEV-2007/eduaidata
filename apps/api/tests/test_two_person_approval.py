"""Four-eyes rule for real-data dataset versions: whoever imported or triggered the sync of
the data cannot approve it; a second authorized user can, and the audit records both.
Synthetic versions keep single-reviewer approval. Synthetic test data only."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from eduintel.core.db import Database
from eduintel.modules.audit.models import AuditLog
from eduintel.modules.datasets.models import Layer
from eduintel.modules.datasets.service import new_version
from eduintel.modules.identity.rbac import Role
from eduintel.modules.jobs.models import JobRun, RunStatus, RunTrigger

from .conftest import LoginAs, MakeUser
from .test_data_platform import MakeOrg


async def _gold_version(db: Database, org: uuid.UUID, *, synthetic: bool) -> uuid.UUID:
    async with db.sessionmaker() as session:
        version = await new_version(
            session,
            organization_id=org,
            name="assessment_analytics",
            layer=Layer.GOLD,
            is_synthetic=synthetic,
            row_count=0,
            quality_score=100.0,
            retention_policy="gold_indefinite",
            lineage={},
        )
        await session.commit()
        return version.id


async def _manual_sync_by(db: Database, user: uuid.UUID) -> None:
    async with db.sessionmaker() as session:
        session.add(
            JobRun(
                id=uuid.uuid4(),
                kind="eduexport_sync",
                trigger=RunTrigger.MANUAL.value,
                status=RunStatus.SUCCEEDED.value,
                requested_by=user,
                attempt=1,
                result={},
            )
        )
        await session.commit()


async def test_importer_cannot_approve_real_data_but_a_second_user_can(
    db: Database, make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    org = await make_org()
    importer = await make_user((Role.PLATFORM_ADMIN, None), mfa=True)
    reviewer = await make_user((Role.PLATFORM_ADMIN, None), mfa=True)
    await _manual_sync_by(db, importer.id)  # the importer triggered the real-data sync
    version_id = await _gold_version(db, org, synthetic=False)

    own = await (await login_as(importer)).post(f"/api/v1/datasets/versions/{version_id}/approve")
    assert own.status_code == 403 and "Two-person rule" in own.text
    other = await (await login_as(reviewer)).post(f"/api/v1/datasets/versions/{version_id}/approve")
    assert other.status_code == 200, other.text
    assert other.json()["privacy_status"] == "approved"
    assert other.json()["reviewed_by"] == str(reviewer.id)

    async with db.sessionmaker() as session:
        entry = await session.scalar(
            select(AuditLog).where(
                AuditLog.action == "dataset.version_approved",
                AuditLog.resource_id == str(version_id),
            )
        )
    assert entry is not None and entry.actor_id == reviewer.id
    assert entry.metadata_["imported_by"] == [str(importer.id)]
    assert entry.metadata_["is_synthetic"] is False and entry.metadata_["reviewed_at"]


async def test_importer_cannot_reject_either_and_synthetic_keeps_single_review(
    db: Database, make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg
) -> None:
    org = await make_org()
    importer = await make_user((Role.PLATFORM_ADMIN, None), mfa=True)
    await _manual_sync_by(db, importer.id)
    client = await login_as(importer)
    real = await _gold_version(db, org, synthetic=False)
    assert (await client.post(f"/api/v1/datasets/versions/{real}/reject")).status_code == 403
    synthetic = await _gold_version(db, org, synthetic=True)
    approved = await client.post(f"/api/v1/datasets/versions/{synthetic}/approve")
    assert approved.status_code == 200, approved.text
