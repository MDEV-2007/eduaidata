"""Optional LLM explanation layer with a numeric guard (spec §4.3).

An explainer only rephrases an answer that is already complete. Its text is accepted
only if every number in it also appears in the validated answer; otherwise it is dropped
and the deterministic template stands. No provider is configured by default.
"""

from __future__ import annotations

import json
import re
from typing import Any, Protocol

from eduintel.modules.assistant.answer import Answer

_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:[.,]\d+)?")


class Explainer(Protocol):
    async def explain(self, question: str, answer: dict[str, Any]) -> str: ...


def _numbers(text: str) -> set[float]:
    return {round(float(n.replace(",", ".")), 1) for n in _NUMBER.findall(text)}


def allowed_numbers(answer: Answer) -> set[float]:
    """Numbers present in the validated answer, also as percentages of shares."""
    payload = json.dumps(
        {
            "summary": answer.summary,
            "facts": [f.value for f in answer.facts],
            "table": answer.table,
        },
        default=str,
    )
    found = _numbers(payload)
    return found | {round(n * 100, 1) for n in found if -1 <= n <= 1}


def invented_numbers(text: str, answer: Answer) -> list[float]:
    allowed = allowed_numbers(answer)
    return sorted(n for n in _numbers(text) if n not in allowed)


async def apply(explainer: Explainer | None, question: str, answer: Answer) -> Answer:
    if explainer is None or not answer.answered:
        return answer
    try:
        text = await explainer.explain(question, answer.to_dict())
    except Exception:  # provider outage never breaks the deterministic answer
        answer.caveats.append("AI explanation unavailable; showing the validated summary.")
        return answer
    if invented_numbers(text, answer):
        answer.caveats.append("AI explanation rejected: it contained unvalidated numbers.")
        return answer
    answer.explanation = text
    answer.explanation_source = "llm"
    return answer
