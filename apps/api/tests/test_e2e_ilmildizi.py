"""End-to-end IlmIldizi -> EduIntelligence over real HTTP (synthetic data only).

Skipped unless a local IlmIldizi test server is running and described by:
  ILMILDIZI_E2E_URL      http://127.0.0.1:<port>   (never a production URL)
  ILMILDIZI_E2E_KEY_ID / ILMILDIZI_E2E_SECRET      a throw-away test key
  ILMILDIZI_E2E_ACTION   command that runs one IlmIldizi-side action; the action name is
                         passed in the E2E_ACTION environment variable and the command
                         prints one JSON line.
The IlmIldizi server must run with EDUEXPORT_IS_SYNTHETIC=True on a scratch database.
"""

# ruff: noqa: F811  (pytest fixtures imported from test_data_platform are parameters here)
from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.client import EduExportClient
from eduintel.modules.sync.engine import sync_source
from eduintel.modules.sync.models import SyncState

from .test_data_platform import (  # noqa: F401  (fixtures)
    Platform,
    _contract,
    _source,
    ch,
    deps,
    platform,
)

URL = os.environ.get("ILMILDIZI_E2E_URL", "")
pytestmark = pytest.mark.skipif(
    not URL.startswith(("http://127.0.0.1", "http://localhost")),
    reason="needs a local IlmIldizi test server (ILMILDIZI_E2E_URL)",
)
CONTRACTS = Path(__file__).resolve().parents[3] / "data" / "contracts" / "ilmildizi"
MARK = "PIIMARKER"
ALLOWED = {
    "assessment_attempts": None,
    "question_responses": None,
}


def _ilm(action: str) -> dict[str, Any]:
    out = subprocess.run(  # noqa: S602 - test-only command from the test environment
        os.environ["ILMILDIZI_E2E_ACTION"],
        shell=True,
        env={**os.environ, "E2E_ACTION": action},
        capture_output=True,
        text=True,
        timeout=300,
        check=True,
    ).stdout
    line = [x for x in out.splitlines() if x.startswith("{")][-1]
    result: dict[str, Any] = json.loads(line)
    return result


def _client(url: str = URL) -> EduExportClient:
    return EduExportClient(
        url,
        os.environ["ILMILDIZI_E2E_KEY_ID"],
        os.environ["ILMILDIZI_E2E_SECRET"],
        allow_insecure=True,
    )


def _by(results: list[Any]) -> dict[str, Any]:
    return {r.dataset: r for r in results}


async def _silver(deps: PipelineDeps, sql: str, source: uuid.UUID) -> list[Any]:
    result = await deps.clickhouse.query(sql, parameters={"s": source})
    return list(result.result_rows)


async def _cursors(deps: PipelineDeps, source: uuid.UUID) -> dict[str, Any]:
    async with deps.sessionmaker() as session:
        rows = await session.scalars(select(SyncState).where(SyncState.source_id == source))
        return {s.dataset: (s.cursor, s.records_synced) for s in rows}


async def test_ilmildizi_to_eduintelligence_end_to_end(
    platform: Platform, deps: PipelineDeps
) -> None:
    source = await _source(platform.admin, platform.org)  # synthetic source
    for name in ("assessment_attempts", "question_responses"):
        document = (CONTRACTS / f"{name}.v1.5.0.yaml").read_text("utf-8")
        ALLOWED[name] = {
            line.split("name:")[1].split(",")[0].strip()
            for line in document.splitlines()
            if line.strip().startswith("- {name:")
        }
        contract = await _contract(platform.admin, source, document)
        approved = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert approved.status_code == 200, approved.text
    src = uuid.UUID(source)
    expected = _ilm("counts")

    async def counts() -> tuple[int, int]:
        rows = await _silver(
            deps,
            "SELECT (SELECT count() FROM ei_silver.assessment_attempts FINAL "
            "WHERE source_id = {s:UUID}), (SELECT count() FROM ei_silver.question_responses "
            "FINAL WHERE source_id = {s:UUID})",
            src,
        )
        return rows[0][0], rows[0][1]

    # 1. full sync: everything exportable arrives
    client = _client()
    first = _by(await sync_source(deps, client, src))
    assert all(r.error is None for r in first.values()), first
    assert await counts() == (expected["attempts"], expected["answers"])

    # 2. repeated sync is idempotent
    again = _by(await sync_source(deps, client, src))
    assert all(r.error is None for r in again.values()), again
    assert again["assessment_attempts:changes"].records == 0
    assert await counts() == (expected["attempts"], expected["answers"])

    # 3. only contract fields leave IlmIldizi, no personal data
    for dataset in ("assessment_attempts", "question_responses", "labels"):
        page = await client.page(dataset, limit=500)
        raw = json.dumps(page.records)
        assert MARK not in raw, f"personal data in {dataset}"
        if dataset in ALLOWED:
            allowed = ALLOWED[dataset] or set()
            extra = {k for r in page.records for k in r} - allowed
            assert not extra, f"{dataset} exports fields outside the contract: {extra}"
    await client.aclose()

    # 4. an edited answer key creates a new version; old answers keep theirs
    edited = _ilm("edit_key")
    _ilm("answer_again")
    synced = _by(await sync_source(deps, _client(), src))
    assert all(r.error is None for r in synced.values()), synced
    qid = uuid.uuid5(src, f"q:{edited['question']}")
    result = await deps.clickhouse.query(
        "SELECT question_version, count() FROM ei_silver.question_responses FINAL "
        "WHERE source_id = {s:UUID} AND question_id = {q:UUID} "
        "GROUP BY question_version ORDER BY question_version",
        parameters={"s": src, "q": qid},
    )
    versions = list(result.result_rows)
    assert versions[0][0] == 1 and versions[-1][0] == edited["version"], versions
    assert sum(n for _, n in versions) == expected["attempts"] + 1

    # 5. IlmIldizi unavailable: the run fails safely and no cursor moves
    before = await _cursors(deps, src)
    offline = _by(await sync_source(deps, _client("http://127.0.0.1:9"), src))
    assert any(r.error for r in offline.values()), offline
    assert await _cursors(deps, src) == before
