"""Deterministic intent detection (no LLM). English, Uzbek (Latin) and Russian keywords.

The assistant only answers question types it has an approved plan for; anything else is
UNKNOWN and gets a list of supported questions instead of a guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Intent(StrEnum):
    TOPIC_STRUGGLE = "topic_struggle"
    PERSISTENT_GAPS = "persistent_gaps"
    ITEM_REVIEW = "item_review"
    LOW_DISCRIMINATION = "low_discrimination"
    TREND = "trend"
    SUBJECT_IMPROVEMENT = "subject_improvement"
    RELIABILITY = "reliability"
    STATISTICAL_SUPPORT = "statistical_support"
    OVERVIEW = "overview"
    LEARNING_PATTERNS = "learning_patterns"  # recognized, but not answerable from aggregates
    UNKNOWN = "unknown"


# Order matters for ties: more specific intents first.
KEYWORDS: dict[Intent, tuple[str, ...]] = {
    Intent.LEARNING_PATTERNS: (
        "correlat",
        "learning pattern",
        "behavio",
        "habit",
        "korrelyats",
        "bog'liq",
        "odat",
        "xulq",
        "коррел",
        "поведен",
        "привыч",
    ),
    Intent.PERSISTENT_GAPS: (
        "persist",
        "over time",
        "still weak",
        "remain",
        "chronic",
        "doimiy",
        "saqlanib",
        "hamon",
        "uzoq vaqt",
        "сохраня",
        "постоян",
        "хронич",
    ),
    Intent.LOW_DISCRIMINATION: (
        "discriminat",
        "separate strong",
        "distinguish",
        "diskriminats",
        "ajrat",
        "дискримин",
        "различа",
    ),
    Intent.ITEM_REVIEW: (
        "ambiguous",
        "wording",
        "require review",
        "need review",
        "needs review",
        "bad question",
        "faulty",
        "misfit",
        "item quality",
        "question quality",
        "noaniq",
        "tekshiruv",
        "ko'rib chiq",
        "sifatsiz",
        "savol sifati",
        "двусмыс",
        "формулиров",
        "пересмотр",
        "качество вопрос",
    ),
    Intent.STATISTICAL_SUPPORT: (
        "statistically",
        "significan",
        "supported by",
        "conclusion",
        "statistik",
        "ahamiyat",
        "xulosalar",
        "статистич",
        "значим",
        "вывод",
    ),
    Intent.RELIABILITY: (
        "reliab",
        "trustworth",
        "confidence",
        "uncertain",
        "how accurate",
        "margin of error",
        "ishonchli",
        "aniqlik",
        "noaniqlik",
        "надёжн",
        "надежн",
        "доверит",
        "точност",
    ),
    Intent.SUBJECT_IMPROVEMENT: (
        "improve",
        "improvement",
        "progress",
        "most growth",
        "greatest",
        "yaxshilan",
        "o'sish",
        "rivoj",
        "улучш",
        "прогресс",
        "рост",
    ),
    Intent.TREND: (
        "trend",
        "change",
        "across assessments",
        "over months",
        "dynamic",
        "evolv",
        "o'zgar",
        "dinamika",
        "tendens",
        "тренд",
        "динамик",
        "измен",
    ),
    Intent.TOPIC_STRUGGLE: (
        "struggl",
        "weak",
        "difficult topic",
        "hardest topic",
        "knowledge gap",
        "gap",
        "why",
        "problem topic",
        "qiynal",
        "zaif",
        "qiyin mavzu",
        "bo'shliq",
        "nega",
        "nima uchun",
        "затрудн",
        "слаб",
        "пробел",
        "почему",
    ),
    Intent.OVERVIEW: (
        "overview",
        "summary",
        "overall",
        "how are",
        "general",
        "umumiy",
        "xulosa ber",
        "holat",
        "обзор",
        "в целом",
        "сводк",
    ),
}

_APOSTROPHES = re.compile("[‘’ʻʼ`´]")


def normalize(text: str) -> str:
    return " ".join(_APOSTROPHES.sub("'", text.lower()).split())


@dataclass(frozen=True, slots=True)
class Detection:
    intent: Intent
    matched: tuple[str, ...]
    confidence: float  # share of all keyword hits that belong to the chosen intent


def detect(question: str) -> Detection:
    text = normalize(question)
    hits = {intent: tuple(k for k in words if k in text) for intent, words in KEYWORDS.items()}
    total = sum(len(h) for h in hits.values())
    if not total:
        return Detection(Intent.UNKNOWN, (), 0.0)
    best = max(KEYWORDS, key=lambda i: len(hits[i]))  # max keeps the first on ties
    return Detection(best, hits[best], round(len(hits[best]) / total, 2))


_GRADE = re.compile(r"(?:grade|class|класс)\s*(\d{1,2})|(\d{1,2})\s*-?\s*(?:sinf|класс|grade)")


def grade(question: str) -> int | None:
    match = _GRADE.search(normalize(question))
    if not match:
        return None
    value = int(match.group(1) or match.group(2))
    return value if 0 <= value <= 12 else None


def granularity(question: str) -> str:
    text = normalize(question)
    if any(w in text for w in ("quarter", "chorak", "квартал")):
        return "quarter"
    if any(w in text for w in ("year", "yillik", "yil ", "год")):
        return "year"
    return "month"


def match_label(question: str, labels: dict[str, str]) -> str | None:
    """Id of the longest label that appears as whole words in the question."""
    text = f" {normalize(question)} "
    best: tuple[int, str] | None = None
    for entity_id, label in labels.items():
        name = normalize(label)
        found = len(name) >= 3 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text)
        if found and (best is None or len(name) > best[0]):
            best = (len(name), entity_id)
    return best[1] if best else None
