"""G4: question content versions are separate items in gold, analytics and calibration;
response-time medians come from measured answers only (G1)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from eduintel.modules.analytics.service import approx_rt_median
from eduintel.modules.ingestion.pipeline import PipelineDeps
from eduintel.modules.ml.service import item_id
from eduintel.synthetic import generate

from .test_analytics import _approve_current, _q
from .test_data_platform import (  # noqa: F401  (fixtures)
    ATTEMPTS_YAML,
    RESPONSES_YAML,
    Platform,
    _contract,
    _run,
    _upload,
    ch,
    deps,
    platform,
)


def _versioned(document: str, field: str) -> str:
    lines = document.replace("version: 1.0.0", "version: 1.3.0").splitlines()
    last = max(i for i, line in enumerate(lines) if line.startswith("  - {name:"))
    lines.insert(
        last + 1,
        f"  - {{name: {field}, type: integer, required: false, class: P0, destination: {field}}}",
    )
    return "\n".join(lines) + "\n"


def test_item_id_is_stable_and_separates_versions() -> None:
    q = uuid.uuid4()
    assert item_id(q, None) == q and item_id(q, 0) == q
    assert item_id(q, 2) == item_id(q, 2) != item_id(q, 3) != q
    # ADR 0012: answers from before versioning (NULL/0) and version 1 stay separate items,
    # even when the content may not have changed; nothing merges them automatically.
    assert item_id(q, 1) != item_id(q, None)


def test_rt_median_from_histogram() -> None:
    assert approx_rt_median([0] * 10) is None
    # 10 answers in 2-5 s, 10 in 5-10 s: median at the 5 s edge
    assert approx_rt_median([0, 10, 10, 0, 0, 0, 0, 0, 0, 0]) == 5000.0
    assert approx_rt_median([0] * 9 + [4]) == 600_000.0  # open-ended last bucket


async def test_edited_question_versions_are_separate_items(
    platform: Platform, deps: PipelineDeps, tmp_path: Path
) -> None:
    for document, field in (
        (ATTEMPTS_YAML, "assessment_version"),
        (RESPONSES_YAML, "question_version"),
    ):
        contract = await _contract(
            platform.admin, str(platform.source), _versioned(document, field)
        )
        approved = await platform.admin.post(f"/api/v1/contracts/{contract['id']}/approve")
        assert approved.status_code == 200, approved.text

    files = {f.dataset: f for f in generate(tmp_path, seed=9, learners=300, months=4)}
    rows = [
        json.loads(line)
        for line in files["question_responses"].path.read_text("utf-8").splitlines()
        if line
    ]
    target = rows[0]["question_key"]
    months = sorted({r["response_date"][:7] for r in rows})
    for row in rows:
        # The target question is edited after the first two months.
        late = row["response_date"][:7] in months[2:]
        row["question_version"] = 2 if (row["question_key"] == target and late) else 1
    responses = "".join(json.dumps(r) + "\n" for r in rows).encode()
    attempts = files["assessment_attempts"].path.read_bytes()
    for name, payload in (("assessment_attempts", attempts), ("question_responses", responses)):
        upload = await _upload(
            platform.admin, platform.source, name, payload, contract_version="1.3.0"
        )
        job = await _run(platform.admin, deps, upload)
        assert job["status"] == "completed", job
    labels = json.loads((tmp_path / "labels.json").read_text())
    for kind, items in labels.items():
        await platform.admin.put(
            f"/api/v1/sources/{platform.source}/labels", json={"kind": kind, "items": items}
        )
    await _approve_current(platform)

    body = (
        await platform.admin.get("/api/v1/analytics/questions", params=_q(platform, limit=500))
    ).json()
    target_id = str(uuid.uuid5(platform.source, target))
    versions = sorted(
        (q["question_version"], q["content_changed"])
        for q in body["data"]
        if q["question_id"] == target_id
    )
    assert versions == [(1, True), (2, True)]
    labels_seen = {q["question"] for q in body["data"] if q["question_id"] == target_id}
    assert all("(v" in label for label in labels_seen)
    other = next(q for q in body["data"] if q["question_id"] != target_id)
    assert other["content_changed"] is False
    timed = [q for q in body["data"] if q["timed_share"] is not None]
    assert timed and all(q["timed_share"] == 1.0 for q in timed)  # synthetic: every answer timed
