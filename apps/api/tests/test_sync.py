"""Pull sync engine against the synthetic eduexport simulator."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from eduintel.modules.ingestion.models import ImportJob
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.sync.client import EduExportClient, EduExportError, canonical_query, signature
from eduintel.modules.sync.engine import SyncError, reset_source_sync, sync_source
from eduintel.modules.sync.models import SyncState
from eduintel.modules.sync.simulator import EduExportSimulator

from .test_data_platform import (  # noqa: F401  (fixtures)
    ATTEMPTS_YAML,
    RESPONSES_YAML,
    Platform,
    _contract,
    _source,
    ch,
    deps,
    platform,
)

KEY, SECRET = "k-test", "s3cret-for-tests"
_CONTRACT_DIR = Path(__file__).resolve().parents[3] / "data" / "contracts" / "ilmildizi"
ILMILDIZI_CONTRACTS = {
    name: (_CONTRACT_DIR / f"{name}.v1.5.0.yaml").read_text("utf-8")
    for name in ("assessment_attempts", "question_responses")
}


async def _no_sleep(_: float) -> None:
    return None


def _client(sim: EduExportSimulator, secret: str = SECRET) -> EduExportClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(sim.handler))
    return EduExportClient(
        "http://sim.invalid", KEY, secret, http=http, allow_insecure=True, sleep=_no_sleep
    )


def _by(results: list[Any]) -> dict[str, Any]:
    return {r.dataset: r for r in results}


async def _states(deps: PipelineDeps, source: uuid.UUID) -> dict[str, SyncState]:
    async with deps.sessionmaker() as session:
        rows = await session.scalars(select(SyncState).where(SyncState.source_id == source))
        return {s.dataset: s for s in rows}


def test_https_required_and_signature_is_deterministic() -> None:
    with pytest.raises(EduExportError):
        EduExportClient("http://ilmildizi.example", KEY, SECRET)
    a = signature(b"k", "GET", "/p", "limit=5", "1")
    assert a == signature(b"k", "GET", "/p", "limit=5", "1")
    assert a != signature(b"k", "GET", "/p", "limit=6", "1")


async def test_full_then_incremental_sync(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=150, months=2)
    attempts = len(sim.data["assessment_attempts"])
    responses = len(sim.data["question_responses"])
    client = _client(sim)
    reported: list[tuple[str, dict[str, Any]]] = []

    async def progress(event: str, details: dict[str, Any]) -> None:
        reported.append((event, details))
        if event == "sync.batch" and len(reported) == 3:
            raise RuntimeError("reporter down")  # must not affect the sync

    results = _by(
        await sync_source(
            deps, client, platform.source, page_size=400, batch_records=2000, progress=progress
        )
    )
    started = [d["step"] for e, d in reported if e == "sync.step.started"]
    finished = {d["step"]: d for e, d in reported if e == "sync.step.finished"}
    assert started[:3] == ["labels", "assessment_attempts", "question_responses"]
    assert set(started) == set(finished)
    assert finished["question_responses"]["records"] == responses
    batches = [d for e, d in reported if e == "sync.batch" and d["step"] == "question_responses"]
    assert len(batches) == finished["question_responses"]["batches"] > 1
    # Only step names and counts are reported, never record contents.
    allowed = {
        "step",
        "records",
        "batches",
        "complete",
        "error",
        "received",
        "duplicates",
        "rejected",
    }
    assert all(set(d) <= allowed for _, d in reported)
    assert all(r.error is None for r in results.values()), results
    assert results["assessment_attempts"].records == attempts
    assert results["question_responses"].records == responses
    assert results["question_responses"].batches > 1  # batching exercised
    states = await _states(deps, platform.source)
    assert states["assessment_attempts"].records_synced == attempts
    assert states["assessment_attempts"].pending_job_id is None

    # Nothing new: no batches, no jobs.
    again = _by(await sync_source(deps, client, platform.source, page_size=400))
    assert again["assessment_attempts"].batches == 0

    # New records at the source: only they are pulled.
    extra = [
        {**r, "attempt_key": r["attempt_key"] + "-new"} for r in sim.data["assessment_attempts"][:7]
    ]
    sim.append("assessment_attempts", extra)
    third = _by(await sync_source(deps, client, platform.source, page_size=400))
    assert third["assessment_attempts"].records == 7

    labels = await platform.admin.get(
        "/api/v1/analytics/filters",
        params={"organization_id": str(platform.org), "synthetic": "true"},
    )
    assert labels.status_code == 200


async def test_failure_keeps_cursor_and_next_run_resumes(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=60, months=1)
    client = _client(sim)
    first = await sync_source(deps, client, platform.source, page_size=50, max_batches=1)
    assert all(r.error is None for r in first)
    states = await _states(deps, platform.source)
    cursor = states["assessment_attempts"].cursor
    assert cursor is not None

    sim.fail_next = 4  # source outage that outlasts the client's 4 attempts
    failed = await sync_source(deps, client, platform.source, page_size=50)
    assert any(r.error for r in failed)
    assert (await _states(deps, platform.source))["assessment_attempts"].cursor == cursor

    done = _by(await sync_source(deps, client, platform.source, page_size=50))
    assert all(r.error is None for r in done.values())
    final = await _states(deps, platform.source)
    assert final["assessment_attempts"].records_synced == len(sim.data["assessment_attempts"])
    async with deps.sessionmaker() as session:
        jobs = (
            await session.scalars(select(ImportJob).where(ImportJob.source_id == platform.source))
        ).all()
    assert all(j.status in ("completed", "partially_completed") for j in jobs)


async def test_bad_signature_and_real_data_guard(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=20, months=1)
    results = await sync_source(deps, _client(sim, secret="wrong"), platform.source)
    assert any(r.error and "401" in r.error for r in results)

    real = uuid.UUID(await _source(platform.admin, platform.org, source_type="platform"))
    with pytest.raises(SyncError, match="real learner data"):
        await sync_source(deps, _client(sim), real)


def test_signature_matches_shared_vector() -> None:
    """Same vector is asserted in IlmIldizi's tests/test_eduexport.py."""
    query = canonical_query({"limit": "5", "cursor": "WzAsIDBd"})
    assert query == "cursor=WzAsIDBd&limit=5"
    got = signature(b"k" * 32, "GET", "/api/eduexport/v1/labels", query, "1700000000")
    assert got == "0fbed5d11dcfd0ce31ef9efd10c932f254aa20f83247e13543be367a26d68837"


async def _silver_rows(deps: PipelineDeps, source: uuid.UUID, pseudonym: str) -> int:
    total = 0
    for table in ("assessment_attempts", "question_responses"):
        result = await deps.clickhouse.query(
            f"SELECT count() FROM ei_silver.{table} FINAL "  # noqa: S608 fixed names
            "WHERE source_id = {s:UUID} AND learner_pseudonym = {p:String}",
            parameters={"s": source, "p": pseudonym},
        )
        total += int(result.result_rows[0][0])
    return total


async def test_deletions_feed_erases_learner_rows(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=40, months=1)
    client = _client(sim)
    await sync_source(deps, client, platform.source)
    victim = sim.data["assessment_attempts"][0]["learner_pseudonym"]
    other = next(
        r["learner_pseudonym"]
        for r in sim.data["assessment_attempts"]
        if r["learner_pseudonym"] != victim
    )
    assert await _silver_rows(deps, platform.source, victim) > 0

    sim.data["deletions"].append({"learner_pseudonym": victim, "deleted_at": "2026-11-18"})
    results = _by(await sync_source(deps, client, platform.source))
    assert results["deletions"].records == 1
    assert await _silver_rows(deps, platform.source, victim) == 0
    assert await _silver_rows(deps, platform.source, other) > 0  # nobody else touched
    again = _by(await sync_source(deps, client, platform.source))
    assert again["deletions"].records == 0  # cursor advanced


async def test_client_rejects_oversized_pages(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        rows = [{"kind": "subject", "key": str(i), "label": "x"} for i in range(10)]
        return httpx.Response(
            200,
            json={
                "contract": "labels",
                "contract_version": "1.0.0",
                "is_synthetic": True,
                "records": rows,
                "has_more": False,
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = EduExportClient("http://x.invalid", KEY, SECRET, http=http, allow_insecure=True)
    with pytest.raises(EduExportError, match="more records"):
        await client.page("labels", limit=5)


async def test_real_source_stays_blocked_while_legal_basis_is_pending(
    platform: Platform, deps: PipelineDeps, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both production guards, independently: the approval flag and the pending contract."""
    real = uuid.UUID(await _source(platform.admin, platform.org, source_type="platform"))
    for name in ("assessment_attempts", "question_responses"):
        contract = await _contract(platform.admin, str(real), ILMILDIZI_CONTRACTS[name])
        refused = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert refused.status_code != 200  # legal_basis: pending
    sim = EduExportSimulator(
        tmp_path, key_id=KEY, secret=SECRET, learners=20, months=1, is_synthetic=False
    )
    client = _client(sim)

    # Guard 1: EI_EDUEXPORT_REAL_DATA_APPROVED=false refuses before any request.
    monkeypatch.setattr(deps.settings, "eduexport_real_data_approved", False)
    with pytest.raises(SyncError, match="real learner data"):
        await sync_source(deps, client, real)
    assert sim.requests == 0

    # Guard 2: even with the flag set, pending contracts block everything (labels too).
    monkeypatch.setattr(deps.settings, "eduexport_real_data_approved", True)
    with pytest.raises(SyncError, match="no active contract"):
        await sync_source(deps, client, real)
    assert sim.requests == 0
    async with deps.sessionmaker() as session:
        jobs = (await session.scalars(select(ImportJob).where(ImportJob.source_id == real))).all()
    assert jobs == []


# --------------------------------------------------------------------------- change feed (G2)


def _with_revision(document: str, version: str = "1.4.0") -> str:
    """Synthetic contract with the optional source_revision field (change feed)."""
    lines = document.replace("version: 1.0.0", f"version: {version}").splitlines()
    last_field = max(i for i, line in enumerate(lines) if line.startswith("  - {name:"))
    lines.insert(
        last_field + 1,
        "  - {name: source_revision, type: integer, required: false, class: P1, "
        "destination: source_revision}",
    )
    return "\n".join(lines) + "\n"


async def _silver(deps: PipelineDeps, sql: str, source: uuid.UUID, **params: Any) -> list[Any]:
    result = await deps.clickhouse.query(sql, parameters={"s": source, **params})
    return list(result.result_rows)


async def test_change_feed_applies_corrections_and_invalidations(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    for document in (ATTEMPTS_YAML, RESPONSES_YAML):
        contract = await _contract(platform.admin, str(platform.source), _with_revision(document))
        approved = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert approved.status_code == 200, approved.text
    sim = EduExportSimulator(
        tmp_path, key_id=KEY, secret=SECRET, learners=40, months=1, change_feed=True
    )
    client = _client(sim)
    first = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in first.values()), first
    assert first["assessment_attempts"].complete and first["question_responses"].complete

    attempts = sim.data["assessment_attempts"]
    fixed_key, flagged_key, edited_key = (a["attempt_key"] for a in attempts[:3])
    q_total = next(a["question_count"] for a in attempts if a["attempt_key"] == fixed_key)
    sim.revise_attempt(
        fixed_key,
        correct_count=q_total,
        incorrect_count=0,
        unanswered_count=0,
        total_score=q_total,
        normalized_score=100.0,
    )
    sim.invalidate_attempt(flagged_key, "cheating_flagged")
    dropped_q = next(
        r["question_key"] for r in sim.data["question_responses"] if r["attempt_key"] == edited_key
    )
    sim.delete_answer(edited_key, dropped_q)

    second = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in second.values()), second
    assert second["assessment_attempts:changes"].records == 2  # revised + edited
    assert second["invalidations"].records == 2  # flagged attempt + deleted answer

    def att(key: str) -> uuid.UUID:
        return uuid.uuid5(platform.source, key)

    score = await _silver(
        deps,
        "SELECT normalized_score FROM ei_silver.assessment_attempts FINAL "
        "WHERE source_id = {s:UUID} AND attempt_id = {a:UUID}",
        platform.source,
        a=att(fixed_key),
    )
    assert score == [(100.0,)]  # the correction replaced the snapshot row
    gone = await _silver(
        deps,
        "SELECT (SELECT count() FROM ei_silver.assessment_attempts FINAL "
        "WHERE source_id = {s:UUID} AND attempt_id = {a:UUID}), "
        "(SELECT count() FROM ei_silver.question_responses FINAL "
        "WHERE source_id = {s:UUID} AND attempt_id = {a:UUID})",
        platform.source,
        a=att(flagged_key),
    )
    assert gone == [(0, 0)]
    answer = await _silver(
        deps,
        "SELECT count() FROM ei_silver.question_responses FINAL WHERE source_id = {s:UUID} "
        "AND attempt_id = {a:UUID} AND question_id = {q:UUID}",
        platform.source,
        a=att(edited_key),
        q=att(dropped_q),
    )
    assert answer == [(0,)]

    third = _by(await sync_source(deps, client, platform.source))
    assert third["assessment_attempts:changes"].batches == 0  # nothing new: idempotent
    assert third["invalidations"].records == 0


async def test_change_feed_does_not_skip_a_late_commit(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    """Integration audit H1: a source transaction that took an earlier change seq but
    commits after a later one must still reach silver (eduexport >= 1.4.0)."""
    for document in (ATTEMPTS_YAML, RESPONSES_YAML):
        contract = await _contract(
            platform.admin, str(platform.source), _with_revision(document, "1.4.0")
        )
        approved = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert approved.status_code == 200, approved.text
    sim = EduExportSimulator(
        tmp_path, key_id=KEY, secret=SECRET, learners=30, months=1, change_feed=True
    )
    client = _client(sim)
    first = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in first.values()), first

    keys = [a["attempt_key"] for a in sim.data["assessment_attempts"][:3]]
    late = sim.begin()
    sim.revise_attempt(keys[0], tx=late, normalized_score=11.0)  # earlier seq, still open
    sim.revise_attempt(keys[1], normalized_score=22.0)  # later seq, commits first
    doomed = sim.begin()
    sim.revise_attempt(keys[2], tx=doomed, normalized_score=33.0)

    async def score(key: str) -> list[Any]:
        return await _silver(
            deps,
            "SELECT normalized_score FROM ei_silver.assessment_attempts FINAL "
            "WHERE source_id = {s:UUID} AND attempt_id = {a:UUID}",
            platform.source,
            a=uuid.uuid5(platform.source, key),
        )

    before = {k: await score(k) for k in keys}
    second = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in second.values()), second
    # Held back behind the open transaction, not skipped.
    assert await score(keys[1]) == before[keys[1]]

    sim.commit(late)
    sim.rollback(doomed)
    third = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in third.values()), third
    assert await score(keys[0]) == [(11.0,)]
    assert await score(keys[1]) == [(22.0,)]
    assert await score(keys[2]) == before[keys[2]]  # rolled back: never applied

    again = _by(await sync_source(deps, client, platform.source))
    assert again["assessment_attempts:changes"].records == 0  # re-run is idempotent


async def test_change_feed_older_than_1_4_is_refused(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    for document in (ATTEMPTS_YAML, RESPONSES_YAML):
        contract = await _contract(
            platform.admin, str(platform.source), _with_revision(document, "1.2.0")
        )
        approved = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert approved.status_code == 200, approved.text
    sim = EduExportSimulator(
        tmp_path,
        key_id=KEY,
        secret=SECRET,
        learners=10,
        months=1,
        change_feed=True,
        feed_version="1.2.0",
    )
    results = _by(await sync_source(deps, _client(sim), platform.source))
    assert "1.4.0" in (results["source"].error or "")
    assert "assessment_attempts" not in results  # nothing pulled from an unsafe feed


# --------------------------------------------------------------------------- contract transitions


async def _activate(platform: Platform, documents: list[str]) -> None:
    for document in documents:
        contract = await _contract(platform.admin, str(platform.source), document)
        approved = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert approved.status_code == 200, approved.text


async def _score(deps: PipelineDeps, source: uuid.UUID, key: str) -> list[Any]:
    return await _silver(
        deps,
        "SELECT normalized_score FROM ei_silver.assessment_attempts FINAL "
        "WHERE source_id = {s:UUID} AND attempt_id = {a:UUID}",
        source,
        a=uuid.uuid5(source, key),
    )


async def test_upgrade_from_legacy_cursors_to_change_feed_resnapshots(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    """A source synced without a change feed (eduexport 1.1.0) that is upgraded to 1.4.0:
    corrections made before the first feed run are not in the change log the consumer
    follows (it starts at the head), so the first feed run must re-read everything."""
    sim = EduExportSimulator(tmp_path, key_id=KEY, secret=SECRET, learners=20, months=1)
    client = _client(sim)
    first = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in first.values()), first

    key = sim.data["assessment_attempts"][0]["attempt_key"]
    for row in sim.data["assessment_attempts"]:  # corrected at the source before the upgrade
        if row["attempt_key"] == key:
            row["normalized_score"] = 77.0
    sim.change_feed, sim.contract_version = True, "1.4.0"
    await _activate(
        platform, [_with_revision(ATTEMPTS_YAML, "1.4.0"), _with_revision(RESPONSES_YAML, "1.4.0")]
    )
    upgraded = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in upgraded.values()), upgraded
    assert upgraded["assessment_attempts"].records == len(sim.data["assessment_attempts"])
    assert await _score(deps, platform.source, key) == [(77.0,)]


async def test_upgrade_1_4_to_1_5_waits_for_the_new_contract(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    """The source moves to 1.5.0 before its contract is approved here: nothing is
    imported and no cursor moves; after approval the change is applied, none is lost."""
    await _activate(
        platform, [_with_revision(ATTEMPTS_YAML, "1.4.0"), _with_revision(RESPONSES_YAML, "1.4.0")]
    )
    sim = EduExportSimulator(
        tmp_path, key_id=KEY, secret=SECRET, learners=20, months=1, change_feed=True
    )
    client = _client(sim)
    first = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in first.values()), first

    key = sim.data["assessment_attempts"][1]["attempt_key"]
    sim.contract_version = "1.5.0"
    sim.revise_attempt(key, normalized_score=55.0)
    before = {
        s: (st.cursor, st.records_synced)
        for s, st in (await _states(deps, platform.source)).items()
    }
    blocked = _by(await sync_source(deps, client, platform.source))
    assert any(r.error for r in blocked.values()), blocked  # unknown contract 1.5.0
    after = {
        s: (st.cursor, st.records_synced)
        for s, st in (await _states(deps, platform.source)).items()
    }
    assert after["assessment_attempts:changes"] == before["assessment_attempts:changes"]

    await _activate(
        platform, [_with_revision(ATTEMPTS_YAML, "1.5.0"), _with_revision(RESPONSES_YAML, "1.5.0")]
    )
    resumed = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in resumed.values()), resumed
    assert await _score(deps, platform.source, key) == [(55.0,)]


@pytest.mark.parametrize("old", ["1.2.0", "1.3.0"])
async def test_every_pre_1_4_change_feed_is_refused(
    old: str, platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    await _activate(
        platform, [_with_revision(ATTEMPTS_YAML, old), _with_revision(RESPONSES_YAML, old)]
    )
    sim = EduExportSimulator(
        tmp_path,
        key_id=KEY,
        secret=SECRET,
        learners=10,
        months=1,
        change_feed=True,
        feed_version=old,
    )
    results = _by(await sync_source(deps, _client(sim), platform.source))
    assert "1.4.0" in (results["source"].error or "")
    assert set(results) == {"labels", "source"}  # no record dataset touched


async def test_reset_after_source_restore_resnapshots_without_duplicates(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    """Procedure for HTTP 409 cursor_ahead (source restored into a new cluster): reset the
    source's sync state; the next run re-reads everything and silver has no duplicates."""
    await _activate(
        platform, [_with_revision(ATTEMPTS_YAML, "1.4.0"), _with_revision(RESPONSES_YAML, "1.4.0")]
    )
    sim = EduExportSimulator(
        tmp_path, key_id=KEY, secret=SECRET, learners=15, months=1, change_feed=True
    )
    client = _client(sim)
    first = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in first.values()), first

    async def counts() -> list[Any]:
        return await _silver(
            deps,
            "SELECT (SELECT count() FROM ei_silver.assessment_attempts FINAL "
            "WHERE source_id = {s:UUID}), (SELECT count() FROM ei_silver.question_responses "
            "FINAL WHERE source_id = {s:UUID})",
            platform.source,
        )

    before = await counts()
    with pytest.raises(SyncError, match="reason"):
        await reset_source_sync(deps, platform.source, " ")
    removed = await reset_source_sync(deps, platform.source, "source restored (test)")
    assert removed >= 5
    assert await _states(deps, platform.source) == {}
    again = _by(await sync_source(deps, client, platform.source))
    assert all(r.error is None for r in again.values()), again
    assert again["assessment_attempts"].records == len(sim.data["assessment_attempts"])
    assert await counts() == before  # replaced, not duplicated
