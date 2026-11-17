"""Pure metric formulas over additive gold measures (docs/ANALYTICS_METRICS.md).

Every function takes sums over *non-suppressed* cells only, and returns ``None`` when the
input cannot support the statistic (no data, or too little for a variance).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

BUCKET_WIDTH = 10.0  # normalized score points per distribution bucket


@dataclass(frozen=True, slots=True)
class ScoreSums:
    n: int = 0
    score_sum: float = 0.0
    score_sq_sum: float = 0.0
    questions_total: int = 0
    unanswered_total: int = 0

    def __add__(self, other: ScoreSums) -> ScoreSums:
        return ScoreSums(
            self.n + other.n,
            self.score_sum + other.score_sum,
            self.score_sq_sum + other.score_sq_sum,
            self.questions_total + other.questions_total,
            self.unanswered_total + other.unanswered_total,
        )


def mean(s: ScoreSums) -> float | None:
    return s.score_sum / s.n if s.n else None


def stddev(s: ScoreSums) -> float | None:
    """Sample standard deviation from sum and sum of squares."""
    if s.n < 2:
        return None
    variance = (s.score_sq_sum - s.score_sum * s.score_sum / s.n) / (s.n - 1)
    return math.sqrt(max(variance, 0.0))


def confidence_interval(s: ScoreSums, z: float = 1.96) -> tuple[float, float] | None:
    """95 % normal-approximation CI of the mean."""
    m, sd = mean(s), stddev(s)
    if m is None or sd is None:
        return None
    half = z * sd / math.sqrt(s.n)
    return (max(0.0, m - half), min(100.0, m + half))


def completion_rate(s: ScoreSums) -> float | None:
    """Share of presented questions that were answered."""
    if not s.questions_total:
        return None
    return 1.0 - s.unanswered_total / s.questions_total


def approx_median(buckets: Sequence[int]) -> float | None:
    """Median by linear interpolation inside 10-point buckets (exact medians cannot be
    re-aggregated across cells). Error is at most half a bucket width."""
    total = sum(buckets)
    if total == 0:
        return None
    half = total / 2
    cumulative = 0
    for index, count in enumerate(buckets):
        if count and cumulative + count >= half:
            return index * BUCKET_WIDTH + (half - cumulative) / count * BUCKET_WIDTH
        cumulative += count
    return len(buckets) * BUCKET_WIDTH


def rate(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def relative_change(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or previous == 0:
        return None
    return (current - previous) / previous


def classify_topics(rates: dict[str, float], margin: float = 0.05) -> dict[str, str]:
    """strong / weak / typical relative to the mean topic correct rate (+/- margin)."""
    if not rates:
        return {}
    average = sum(rates.values()) / len(rates)
    return {
        key: "strong"
        if value >= average + margin
        else "weak"
        if value <= average - margin
        else "typical"
        for key, value in rates.items()
    }


def r(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)
