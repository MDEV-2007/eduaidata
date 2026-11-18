"""Data platform: contracts, upload intake, pipeline, idempotency, privacy, suppression."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from eduintel.core.config import Settings
from eduintel.core.db import Database
from eduintel.modules.data_sources.contract_spec import ContractParseError, parse_contract
from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.pipeline import PipelineDeps, process_import
from eduintel.modules.warehouse import clickhouse, gold
from eduintel.synthetic import generate

from .conftest import LoginAs, MakeUser

CONTRACTS = Path(__file__).resolve().parents[3] / "data" / "contracts" / "synthetic"
ATTEMPTS_YAML = (CONTRACTS / "assessment_attempts.v1.0.0.yaml").read_text("utf-8")
RESPONSES_YAML = (CONTRACTS / "question_responses.v1.0.0.yaml").read_text("utf-8")
MakeOrg = Callable[[], Awaitable[uuid.UUID]]

pytestmark = pytest.mark.clickhouse


# --------------------------------------------------------------------------- unit


def test_contract_rejects_identifier_fields_and_sensitive_class() -> None:
    bad = ATTEMPTS_YAML.replace(
        "fields:\n",
        "fields:\n  - {name: phone, type: string, required: false, class: P4, "
        "destination: region_code}\n",
    )
    with pytest.raises(ContractParseError) as exc:
        parse_contract(bad)
    message = str(exc.value)
    assert "P4" in message
    assert "direct identifier" in message


def test_contract_requires_mapped_columns_and_natural_key() -> None:
    missing = "\n".join(
        line for line in ATTEMPTS_YAML.splitlines() if "destination: subject_id" not in line
    )
    with pytest.raises(ContractParseError, match="subject_id"):
        parse_contract(missing)
    wrong_key = ATTEMPTS_YAML.replace("natural_key: [attempt_key]", "natural_key: [subject_key]")
    with pytest.raises(ContractParseError, match="natural_key"):
        parse_contract(wrong_key)


# --------------------------------------------------------------------------- fixtures


@pytest.fixture(scope="session")
async def ch(settings: Settings) -> AsyncIterator[Any]:
    if not clickhouse.ping(settings):
        pytest.skip("ClickHouse not reachable")
    sync = clickhouse.get_client(settings)
    clickhouse.migrate(sync)
    sync.close()
    client = await gold.get_async_client(settings)
    yield client
    await client.close()


@pytest.fixture
def deps(settings: Settings, db: Database, app: FastAPI, ch: Any) -> PipelineDeps:
    app.state.clickhouse = ch  # analytics endpoints share the test client
    return PipelineDeps(settings, db.sessionmaker, app.state.object_store, ch)


@dataclass
class Platform:
    admin: AsyncClient
    org: uuid.UUID
    source: uuid.UUID


async def _source(admin: AsyncClient, org: uuid.UUID, source_type: str = "synthetic") -> str:
    response = await admin.post(
        "/api/v1/sources",
        json={
            "organization_id": str(org),
            "name": "Generator",
            "slug": f"src-{uuid.uuid4().hex[:8]}",
            "source_type": source_type,
        },
    )
    assert response.status_code == 201, response.text
    source_id: str = response.json()["id"]
    return source_id


async def _contract(admin: AsyncClient, source_id: str, document: str) -> dict[str, Any]:
    response = await admin.post(
        f"/api/v1/sources/{source_id}/contracts", json={"document": document}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.fixture
async def platform(make_user: MakeUser, login_as: LoginAs, make_org: MakeOrg) -> Platform:
    org = await make_org()
    admin = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    source_id = await _source(admin, org)
    for document in (ATTEMPTS_YAML, RESPONSES_YAML):
        contract = await _contract(admin, source_id, document)
        approved = await admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert approved.status_code == 200, approved.text
    return Platform(admin, org, uuid.UUID(source_id))


def _jsonl(rows: list[dict[str, Any]]) -> bytes:
    return "".join(json.dumps(r) + "\n" for r in rows).encode()


async def _upload(
    client: AsyncClient,
    source: uuid.UUID,
    dataset: str,
    payload: bytes,
    *,
    record_count: int | None = None,
    sha256: str | None = None,
    contract_version: str = "1.0.0",
) -> Any:
    count = record_count if record_count is not None else payload.count(b"\n")
    return await client.post(
        f"/api/v1/sources/{source}/imports",
        data={
            "dataset": dataset,
            "contract_version": contract_version,
            "record_count": str(count),
            "sha256": sha256 or hashlib.sha256(payload).hexdigest(),
            "is_synthetic": "true",
        },
        files={"file": (f"{dataset}.jsonl", payload, "application/x-ndjson")},
    )


async def _run(client: AsyncClient, deps: PipelineDeps, response: Any) -> dict[str, Any]:
    assert response.status_code in (200, 202), response.text
    job_id = uuid.UUID(response.json()["job"]["id"])
    await process_import(deps, job_id)
    job: dict[str, Any] = (await client.get(f"/api/v1/imports/{job_id}")).json()
    return job


def _attempt(n: int, **overrides: Any) -> dict[str, Any]:
    row = {
        "attempt_key": f"t-{n}",
        "learner_pseudonym": hashlib.sha256(f"learner-{n % 7}".encode()).hexdigest(),
        "assessment_key": "a-1",
        "subject_key": "math",
        "grade_level": 10,
        "assessment_type": "practice",
        "assessment_date": "2026-03-10",
        "question_count": 20,
        "correct_count": 12,
        "incorrect_count": 7,
        "unanswered_count": 1,
        "total_score": 12,
        "normalized_score": 60,
        "completion_duration_s": 900,
        "age_band": "15-17",
        "region_code": "TAS",
    }
    row.update(overrides)
    return row


async def _silver_count(ch: Any, org: uuid.UUID, table: str) -> int:
    return await gold.silver_row_count(ch, table=table, organization_id=org, is_synthetic=True)


# --------------------------------------------------------------------------- end to end


async def test_synthetic_import_end_to_end_and_idempotent(
    platform: Platform, deps: PipelineDeps, ch: Any, tmp_path: Path
) -> None:
    files = {f.dataset: f for f in generate(tmp_path, seed=11, learners=300, months=2)}
    attempts = files["assessment_attempts"]
    payload = attempts.path.read_bytes()

    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", payload),
    )
    assert job["status"] == "completed", job
    assert job["accepted_rows"] == attempts.record_count
    assert await _silver_count(ch, platform.org, "assessment_attempts") == attempts.record_count

    responses = files["question_responses"]
    job_r = await _run(
        platform.admin,
        deps,
        await _upload(
            platform.admin, platform.source, "question_responses", responses.path.read_bytes()
        ),
    )
    assert job_r["status"] == "completed", job_r
    gold_tables = job_r["report"]["gold"]["tables"]
    assert gold_tables["question_cells"]["rows"] > 0
    perf_cells = gold_tables["performance_cells"]
    assert perf_cells["rows"] > perf_cells["suppressed_cells"]

    # Same payload again: same job, nothing reprocessed.
    again = await _upload(platform.admin, platform.source, "assessment_attempts", payload)
    assert again.status_code == 200
    assert again.json()["deduplicated"] is True
    assert again.json()["job"]["id"] == job["id"]

    # Same rows in a different file (different checksum): row-level dedup keeps state equal.
    reordered = b"".join(reversed(payload.splitlines(keepends=True)))
    job2 = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", reordered),
    )
    assert job2["status"] == "completed"
    assert await _silver_count(ch, platform.org, "assessment_attempts") == attempts.record_count

    # Re-running a finished job is a no-op.
    await process_import(deps, uuid.UUID(job2["id"]))
    assert await _silver_count(ch, platform.org, "assessment_attempts") == attempts.record_count

    datasets = (
        await platform.admin.get("/api/v1/datasets", params={"organization_id": str(platform.org)})
    ).json()
    by_name = {(d["layer"], d["name"]): d for d in datasets}
    silver = by_name[("silver", "assessment_attempts")]["current_version"]
    assert silver["row_count"] == attempts.record_count
    assert silver["privacy_status"] == "restricted"
    perf = by_name[("gold", "assessment_analytics")]
    assert perf["is_synthetic"] is True
    assert perf["current_version"]["privacy_status"] == "pending_review"
    assert perf["current_version"]["lineage"]["code_version"] == "test"
    approved = await platform.admin.post(
        f"/api/v1/datasets/versions/{perf['current_version']['id']}/approve"
    )
    assert approved.status_code == 200
    assert approved.json()["privacy_status"] == "approved"


async def test_gold_cells_below_k_are_suppressed(
    platform: Platform, deps: PipelineDeps, ch: Any
) -> None:
    rows = [_attempt(n) for n in range(30)]  # 7 distinct learners < k=10
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(rows)),
    )
    assert job["status"] == "completed", job
    result = await ch.query(
        "SELECT suppressed, attempts, score_sum, length(score_buckets) "
        "FROM ei_gold.performance_cells WHERE organization_id = {org:UUID}",
        parameters={"org": platform.org},
    )
    assert result.result_rows == [(True, None, None, 0)]


async def test_pii_in_upload_fails_and_loads_nothing(
    platform: Platform, deps: PipelineDeps, ch: Any
) -> None:
    rows = [_attempt(n) for n in range(20)]
    rows[5]["assessment_key"] = "ali.valiyev@example.com"
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(rows)),
    )
    assert job["status"] == "failed"
    assert job["error_code"] == "pii_detected"
    assert "ali.valiyev" not in json.dumps(job)
    bronze = await ch.query(
        "SELECT count() FROM ei_bronze.assessment_attempts WHERE import_job_id = {j:UUID}",
        parameters={"j": uuid.UUID(job["id"])},
    )
    assert bronze.result_rows[0][0] == 0
    assert await _silver_count(ch, platform.org, "assessment_attempts") == 0


async def test_unknown_field_fails_the_whole_file(platform: Platform, deps: PipelineDeps) -> None:
    rows = [_attempt(n) for n in range(5)]
    rows[2]["school_name"] = "School 12"
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(rows)),
    )
    assert job["error_code"] == "unknown_fields"
    assert job["report"]["unknown_fields"] == ["school_name"]


async def test_partial_rejection_report_has_rows_not_values(
    platform: Platform, deps: PipelineDeps, ch: Any
) -> None:
    rows = [_attempt(n) for n in range(100)]
    rows[41]["correct_count"] = 19  # breaks the sum rule
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(rows)),
    )
    assert job["status"] == "partially_completed"
    assert (job["accepted_rows"], job["rejected_rows"]) == (99, 1)
    assert job["report"]["rejections"] == {
        "rule:sum:question_count": {"count": 1, "sample_rows": [42]}
    }
    assert await _silver_count(ch, platform.org, "assessment_attempts") == 99


async def test_too_many_rejections_fail(platform: Platform, deps: PipelineDeps) -> None:
    rows = [_attempt(n, grade_level=99 if n % 10 == 0 else 10) for n in range(50)]
    job = await _run(
        platform.admin,
        deps,
        await _upload(platform.admin, platform.source, "assessment_attempts", _jsonl(rows)),
    )
    assert job["error_code"] == "too_many_rejections"
    assert job["report"]["rejections"]["grade_level:max"]["count"] == 5


async def test_intake_rejects_bad_manifest(platform: Platform, deps: PipelineDeps) -> None:
    payload = _jsonl([_attempt(1)])
    bad_sha = await _upload(
        platform.admin, platform.source, "assessment_attempts", payload, sha256="0" * 64
    )
    assert bad_sha.status_code == 400
    assert bad_sha.json()["error"]["code"] == "checksum_mismatch"
    job = await _run(
        platform.admin,
        deps,
        await _upload(
            platform.admin, platform.source, "assessment_attempts", payload, record_count=5
        ),
    )
    assert job["error_code"] == "record_count_mismatch"


async def test_real_source_contract_needs_second_approver_and_legal_basis(
    platform: Platform, make_user: MakeUser, login_as: LoginAs
) -> None:
    source_id = await _source(platform.admin, platform.org, source_type="platform")
    contract = await _contract(platform.admin, source_id, ATTEMPTS_YAML)
    self_approve = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
    assert self_approve.status_code == 403
    second = await login_as(await make_user((Role.PLATFORM_ADMIN, None), mfa=True))
    pending = await second.post(f"/api/v1/contracts/{contract['id']}/approve")
    assert pending.status_code == 400
    assert pending.json()["error"]["code"] == "legal_basis_pending"


async def test_ingestion_access_is_scoped(
    platform: Platform,
    deps: PipelineDeps,
    make_user: MakeUser,
    login_as: LoginAs,
    make_org: MakeOrg,
) -> None:
    job = await _run(
        platform.admin,
        deps,
        await _upload(
            platform.admin, platform.source, "assessment_attempts", _jsonl([_attempt(1)])
        ),
    )
    analyst = await login_as(await make_user((Role.DATA_ANALYST, platform.org)))
    denied = await _upload(analyst, platform.source, "assessment_attempts", _jsonl([_attempt(2)]))
    assert denied.status_code in (403, 404)
    other_org = await make_org()
    engineer = await login_as(await make_user((Role.DATA_ENGINEER, other_org), mfa=True))
    assert (await engineer.get(f"/api/v1/imports/{job['id']}")).status_code == 404
    assert (await engineer.get(f"/api/v1/sources/{platform.source}")).status_code == 404
    assert job["id"] not in {j["id"] for j in (await engineer.get("/api/v1/imports")).json()}
    # Analysts see gold metadata only, never silver.
    layers = {d["layer"] for d in (await analyst.get("/api/v1/datasets")).json()}
    assert layers <= {"gold"}
