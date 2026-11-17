"""Inferential statistics computed from sufficient statistics of gold cells.

Gold stores additive measures per cell (n, sum, sum of squares, counts), never raw rows,
so every test here works from group aggregates. Results equal the textbook tests on the
underlying observations (verified against scipy on raw samples in the test suite).
Suppressed cells are excluded upstream; callers must report that.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from scipy import stats


@dataclass(frozen=True, slots=True)
class GroupSums:
    key: str
    n: int
    total: float  # sum of observations
    total_sq: float  # sum of squared observations

    @property
    def mean(self) -> float:
        return self.total / self.n

    @property
    def variance(self) -> float:
        """Sample variance (n - 1)."""
        return max((self.total_sq - self.total**2 / self.n) / (self.n - 1), 0.0)


def _round(value: float | None, significant: int = 8) -> float | None:
    """Significant-digit rounding: keeps tiny p-values and makes re-runs hash-stable
    against floating-point summation-order noise."""
    if value is None or math.isnan(value) or math.isinf(value):
        return None
    return float(f"{value:.{significant}g}")


def welch_t_test(a: GroupSums, b: GroupSums) -> dict[str, float | None]:
    """Two-sided Welch's t-test for a difference in means, plus Cohen's d (pooled SD)."""
    if a.n < 2 or b.n < 2:
        raise ValueError("each group needs at least 2 observations")
    va, vb = a.variance / a.n, b.variance / b.n
    se = math.sqrt(va + vb)
    diff = a.mean - b.mean
    t = diff / se if se > 0 else math.inf
    df = (va + vb) ** 2 / (va**2 / (a.n - 1) + vb**2 / (b.n - 1)) if se > 0 else math.inf
    p = 2 * stats.t.sf(abs(t), df) if se > 0 else 0.0
    pooled = math.sqrt(((a.n - 1) * a.variance + (b.n - 1) * b.variance) / (a.n + b.n - 2))
    half = stats.t.ppf(0.975, df) * se if se > 0 else 0.0
    return {
        "mean_a": _round(a.mean),
        "mean_b": _round(b.mean),
        "difference": _round(diff),
        "ci95_low": _round(diff - half),
        "ci95_high": _round(diff + half),
        "t": _round(t),
        "df": _round(df),
        "p_value": _round(p),
        "cohens_d": _round(diff / pooled) if pooled > 0 else None,
        "n_a": a.n,
        "n_b": b.n,
    }


def one_way_anova(groups: Sequence[GroupSums]) -> dict[str, float | None]:
    """One-way ANOVA F-test across groups, with eta squared."""
    usable = [g for g in groups if g.n >= 2]
    if len(usable) < 2:
        raise ValueError("ANOVA needs at least 2 groups with 2+ observations")
    n_total = sum(g.n for g in usable)
    grand = sum(g.total for g in usable) / n_total
    ss_between = sum(g.n * (g.mean - grand) ** 2 for g in usable)
    ss_within = sum((g.n - 1) * g.variance for g in usable)
    df_between, df_within = len(usable) - 1, n_total - len(usable)
    ms_within = ss_within / df_within
    f = (ss_between / df_between) / ms_within if ms_within > 0 else math.inf
    p = float(stats.f.sf(f, df_between, df_within)) if ms_within > 0 else 0.0
    return {
        "f": _round(f),
        "df_between": df_between,
        "df_within": df_within,
        "p_value": _round(p),
        "eta_squared": _round(ss_between / (ss_between + ss_within)),
        "groups": len(usable),
        "n": n_total,
    }


def two_proportion_z_test(
    successes_a: int, n_a: int, successes_b: int, n_b: int
) -> dict[str, float | None]:
    """Two-sided z-test for a difference in proportions (pooled), Wald 95 % CI."""
    if n_a == 0 or n_b == 0:
        raise ValueError("both groups need observations")
    pa, pb = successes_a / n_a, successes_b / n_b
    pooled = (successes_a + successes_b) / (n_a + n_b)
    se_pooled = math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    z = (pa - pb) / se_pooled if se_pooled > 0 else 0.0
    se = math.sqrt(pa * (1 - pa) / n_a + pb * (1 - pb) / n_b)
    return {
        "proportion_a": _round(pa),
        "proportion_b": _round(pb),
        "difference": _round(pa - pb),
        "ci95_low": _round(pa - pb - 1.959964 * se),
        "ci95_high": _round(pa - pb + 1.959964 * se),
        "z": _round(z),
        "p_value": _round(2 * float(stats.norm.sf(abs(z)))),
        "n_a": n_a,
        "n_b": n_b,
    }


def weighted_trend(points: Sequence[tuple[float, float, int]]) -> dict[str, float | None]:
    """Weighted least squares of period mean on period index (weights = n per period).

    ``points``: (x, mean, n). Returns slope per period with a 95 % CI and p-value. The
    standard error treats each period mean as one observation (conservative).
    """
    if len(points) < 3:
        raise ValueError("a trend needs at least 3 periods")
    w = [float(n) for _, _, n in points]
    sw = sum(w)
    xbar = sum(wi * x for wi, (x, _, _) in zip(w, points, strict=True)) / sw
    ybar = sum(wi * y for wi, (_, y, _) in zip(w, points, strict=True)) / sw
    sxx = sum(wi * (x - xbar) ** 2 for wi, (x, _, _) in zip(w, points, strict=True))
    sxy = sum(wi * (x - xbar) * (y - ybar) for wi, (x, y, _) in zip(w, points, strict=True))
    slope = sxy / sxx
    intercept = ybar - slope * xbar
    k = len(points)
    residual = sum(
        wi * (y - intercept - slope * x) ** 2 for wi, (x, y, _) in zip(w, points, strict=True)
    )
    df = k - 2
    se = math.sqrt(residual / df / sxx) if df > 0 and sxx > 0 else 0.0
    t = slope / se if se > 0 else math.inf
    half = float(stats.t.ppf(0.975, df)) * se if se > 0 else 0.0
    return {
        "slope_per_period": _round(slope),
        "intercept": _round(intercept),
        "ci95_low": _round(slope - half),
        "ci95_high": _round(slope + half),
        "t": _round(t),
        "df": df,
        "p_value": _round(2 * float(stats.t.sf(abs(t), df))) if se > 0 else 0.0,
        "periods": k,
    }
