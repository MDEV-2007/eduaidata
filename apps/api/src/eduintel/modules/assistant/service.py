"""Education Analytics Assistant query flow (spec §4.2).

question -> intent -> permission and scope -> approved plan (semantic metrics) ->
deterministic analytics -> validated answer -> optional guarded explanation -> audit.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import replace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from eduintel.modules.analytics.service import Analytics, Filters, open_scope
from eduintel.modules.assistant import explain, intents, planner
from eduintel.modules.assistant.answer import compose, run
from eduintel.modules.audit.service import AuditContext, record
from eduintel.modules.identity.principal import Principal


async def ask(
    *,
    session: AsyncSession,
    clickhouse: Any,
    principal: Principal,
    ctx: AuditContext,
    filters: Filters,
    question: str,
    k: int,
    explainer: explain.Explainer | None = None,
) -> dict[str, Any]:
    detection = intents.detect(question)
    # Permission and data scope: raises 404 without gold:read on the organization.
    scope = await open_scope(session, principal, filters, k)
    if scope is None:
        return {
            "question_intent": detection.intent.value,
            "dataset_version": None,
            "answer": None,
            "message": "No approved analytics version yet. Approve a gold version in Datasets.",
        }

    engine = Analytics(session, clickhouse, scope)
    plan_filters: dict[str, str] = {}
    if filters.subject_id is None or filters.topic_id is None:
        options = (await engine.filter_options())["data"]
        if filters.subject_id is None:
            subject = intents.match_label(
                question, {s["id"]: s["label"] for s in options["subjects"]}
            )
            if subject:
                plan_filters["subject_id"] = subject
        if filters.topic_id is None:
            topic = intents.match_label(question, {t["id"]: t["label"] for t in options["topics"]})
            if topic:
                plan_filters["topic_id"] = topic
    if filters.grade is None and (grade := intents.grade(question)) is not None:
        plan_filters["grade"] = str(grade)

    plan = planner.build(
        detection.intent, granularity=intents.granularity(question), filters=plan_filters
    )
    # A topic named in a struggle question is the focus, compared against all topics.
    engine_filters = replace(
        filters,
        subject_id=uuid.UUID(plan_filters["subject_id"])
        if "subject_id" in plan_filters
        else filters.subject_id,
        grade=int(plan_filters["grade"]) if "grade" in plan_filters else filters.grade,
        topic_id=None
        if detection.intent is intents.Intent.TOPIC_STRUGGLE
        else uuid.UUID(plan_filters["topic_id"])
        if "topic_id" in plan_filters
        else filters.topic_id,
    )
    if detection.intent is intents.Intent.TOPIC_STRUGGLE and filters.topic_id:
        plan = replace(plan, filters={**plan.filters, "topic_id": str(filters.topic_id)})
    engine = Analytics(session, clickhouse, replace(scope, filters=engine_filters))

    results = await run(engine, plan)
    answer = compose(results, plan)
    if scope.filters.synthetic:
        answer.caveats.insert(0, "SYNTHETIC DATA: these figures do not describe real learners.")
    if engine.ignored:
        answer.caveats.append(
            "Filters not applicable to this analysis were ignored: "
            + ", ".join(sorted(engine.ignored))
        )
    answer = await explain.apply(explainer, question, answer)

    record(
        session,
        ctx,
        action="assistant.asked",
        organization_id=filters.organization_id,
        resource_type="dataset_version",
        resource_id=scope.version.id,
        metadata={
            # The question text may contain names: store a hash, not the text.
            "question_sha256": hashlib.sha256(question.encode()).hexdigest(),
            "question_chars": len(question),
            "intent": plan.intent.value,
            "confidence": detection.confidence,
            "operations": list(plan.operations),
            "metrics": list(plan.metrics),
            "answered": answer.answered,
            "explanation_source": answer.explanation_source,
            "synthetic": filters.synthetic,
        },
    )
    await session.commit()
    meta = engine.envelope(None, None)
    meta.pop("data")
    return {
        "question_intent": plan.intent.value,
        "confidence": detection.confidence,
        "plan": {
            "operations": list(plan.operations),
            "metrics": list(plan.metrics),
            "granularity": plan.granularity,
            "filters": plan.filters,
        },
        **meta,
        "answer": answer.to_dict(),
    }


def capabilities() -> list[dict[str, Any]]:
    return [
        {
            "intent": intent.value,
            "description": t.description,
            "examples": list(t.examples),
            "metrics": list(t.metrics),
            "answerable": bool(t.operations),
        }
        for intent, t in planner.TEMPLATES.items()
        if intent is not intents.Intent.UNKNOWN
    ]
