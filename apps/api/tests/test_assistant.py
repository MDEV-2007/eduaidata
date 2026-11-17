"""Education Analytics Assistant: intents, approved plans, guard, end-to-end flow."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from eduintel.modules.assistant import explain, intents, planner
from eduintel.modules.assistant.answer import Answer, Fact
from eduintel.modules.assistant.intents import Intent
from eduintel.modules.identity.rbac import Role
from eduintel.modules.ingestion.pipeline import PipelineDeps

from .conftest import LoginAs, MakeUser
from .test_analytics import _approve_current, _import_synthetic
from .test_data_platform import (  # noqa: F401  (fixtures)
    MakeOrg,
    Platform,
    ch,
    deps,
    platform,
)

# --------------------------------------------------------------------------- unit

SPEC_QUESTIONS = {  # extratask.md §4.1
    "Why are students struggling with a particular topic?": Intent.TOPIC_STRUGGLE,
    "Which questions may have ambiguous wording?": Intent.ITEM_REVIEW,
    "Which questions have poor discrimination?": Intent.LOW_DISCRIMINATION,
    "How does student performance change across assessments?": Intent.TREND,
    "Which knowledge gaps persist over time?": Intent.PERSISTENT_GAPS,
    "Which learning patterns correlate with improved outcomes?": Intent.LEARNING_PATTERNS,
    "How reliable are observed test results?": Intent.RELIABILITY,
    "Which conclusions are statistically supported by available data?": (
        Intent.STATISTICAL_SUPPORT
    ),
    "Which subjects show the greatest improvement?": Intent.SUBJECT_IMPROVEMENT,
    "Which assessment items require review?": Intent.ITEM_REVIEW,
    # Uzbek and Russian
    "Qaysi mavzularda o‘quvchilar zaif?": Intent.TOPIC_STRUGGLE,  # noqa: RUF001
    "Qaysi fanlarda eng katta o'sish bor?": Intent.SUBJECT_IMPROVEMENT,
    "Natijalar qanchalik ishonchli?": Intent.RELIABILITY,
    "Какие вопросы требуют пересмотра?": Intent.ITEM_REVIEW,
    "Write me a poem": Intent.UNKNOWN,
}


@pytest.mark.parametrize(("question", "expected"), SPEC_QUESTIONS.items())
def test_intent_detection(question: str, expected: Intent) -> None:
    assert intents.detect(question).intent is expected


def test_entities() -> None:
    assert intents.grade("results of grade 10 in algebra") == 10
    assert intents.grade("9-sinf natijalari") == 9
    assert intents.granularity("quarterly trend by quarter") == "quarter"
    labels = {"a": "Algebra", "b": "Linear Algebra", "c": "Art"}
    assert intents.match_label("why is linear algebra hard", labels) == "b"
    assert intents.match_label("articles", labels) is None  # whole words only


def test_plans_use_only_approved_operations_and_metrics() -> None:
    for intent in Intent:
        planner.validate(planner.build(intent, filters={}))
    with pytest.raises(planner.InvalidPlanError):
        planner.validate(planner.Plan(Intent.OVERVIEW, ("raw_sql",), ()))  # type: ignore[arg-type]
    with pytest.raises(planner.InvalidPlanError):
        planner.validate(planner.Plan(Intent.OVERVIEW, ("overview",), ("made.up",)))
    with pytest.raises(planner.InvalidPlanError):
        planner.build(Intent.OVERVIEW, filters={"learner_id": "x"})


def _answer() -> Answer:
    return Answer(
        "overview",
        True,
        "1200 attempts. Average score 61.4, completion rate 93.5%.",
        [Fact("completion.rate", "Completion rate", 0.935)],
    )


class _Explainer:
    def __init__(self, text: str) -> None:
        self.text = text

    async def explain(self, question: str, answer: dict[str, Any]) -> str:
        return self.text


async def test_guard_rejects_invented_numbers() -> None:
    good = await explain.apply(
        _Explainer("Learners averaged 61.4 points and finished 93.5% of questions."), "q", _answer()
    )
    assert good.explanation_source == "llm"
    bad = await explain.apply(_Explainer("Scores rose by 12% since May."), "q", _answer())
    assert bad.explanation is None and bad.explanation_source == "template"
    assert any("rejected" in c for c in bad.caveats)
    assert (await explain.apply(None, "q", _answer())).explanation is None


# --------------------------------------------------------------------------- integration


async def _ask(client: Any, p: Platform, question: str, **extra: Any) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/assistant/ask",
        json={"organization_id": str(p.org), "synthetic": True, "question": question, **extra},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_assistant_end_to_end(
    platform: Platform,
    deps: PipelineDeps,
    make_user: MakeUser,
    login_as: LoginAs,
    make_org: MakeOrg,
    tmp_path: Path,
) -> None:
    await _import_synthetic(platform, deps, tmp_path, seed=5, learners=300, months=4)
    pending = await _ask(platform.admin, platform, "Give me an overview")
    assert pending["answer"] is None and pending["dataset_version"] is None
    await _approve_current(platform)

    overview = await _ask(platform.admin, platform, "Give me an overview")
    analytics = (
        await platform.admin.get(
            "/api/v1/analytics/overview",
            params={"organization_id": str(platform.org), "synthetic": "true"},
        )
    ).json()["data"]
    facts = {f["metric"]: f["value"] for f in overview["answer"]["facts"]}
    # Same governed metric, same number as the dashboard.
    assert facts["attempts.total"] == analytics["attempts"]
    assert facts["score.mean"] == analytics["average_score"]
    assert overview["answer"]["caveats"][0].startswith("SYNTHETIC DATA")
    assert overview["plan"]["operations"] == ["overview"]

    for question, intent in SPEC_QUESTIONS.items():
        body = await _ask(platform.admin, platform, question)
        assert body["question_intent"] == intent.value
        answer = body["answer"]
        assert answer["summary"]
        assert all(f["kind"] in ("measured", "estimate", "prediction") for f in answer["facts"])
        if intent in (Intent.LEARNING_PATTERNS, Intent.UNKNOWN):
            assert answer["answered"] is False and answer["facts"] == []

    struggle = await _ask(platform.admin, platform, "Why are students struggling with Algebra?")
    assert struggle["plan"]["filters"].get("topic_id")
    assert "Algebra" in struggle["answer"]["summary"]

    capabilities = (await platform.admin.get("/api/v1/assistant/capabilities")).json()
    assert {c["intent"] for c in capabilities} >= {"item_review", "reliability"}

    outsider = await login_as(await make_user((Role.DATA_ANALYST, await make_org())))
    denied = await outsider.post(
        "/api/v1/assistant/ask",
        json={"organization_id": str(platform.org), "synthetic": True, "question": "overview"},
    )
    assert denied.status_code == 404

    audit = (
        await platform.admin.get(
            "/api/v1/audit-logs", params={"organization_id": str(platform.org)}
        )
    ).json()["items"]
    asked = [e for e in audit if e["action"] == "assistant.asked"]
    assert asked
    assert all("question" not in e["metadata"] for e in asked)  # hash only, no text
    assert all(len(e["metadata"]["question_sha256"]) == 64 for e in asked)
