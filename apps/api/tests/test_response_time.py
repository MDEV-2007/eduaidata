"""G1: unknown response times are NULL and never pull medians or averages towards zero.

Runs the exact SQL used by gold (quantileExact over a Nullable column) and by the
analytics questions view (RESPONSE_TIME_EXPR) against ClickHouse."""

from __future__ import annotations

from typing import Any

from eduintel.modules.analytics.service import RESPONSE_TIME_EXPR

from .test_data_platform import ch  # noqa: F401  (fixture)


async def _one(ch: Any, sql: str) -> Any:
    return (await ch.query(sql)).result_rows[0][0]


async def test_median_skips_unknown_times(ch: Any) -> None:
    rows = "(NULL),(100),(300),(NULL),(200)"
    sql = f"SELECT quantileExact(0.5)(x) FROM values('x Nullable(UInt32)', {rows})"
    assert await _one(ch, sql) == 200
    all_null = "SELECT quantileExact(0.5)(x) FROM values('x Nullable(UInt32)', (NULL),(NULL))"
    assert await _one(ch, all_null) is None


async def test_weighted_mean_ignores_months_without_measured_time(ch: Any) -> None:
    table = "values('median_response_time_ms Nullable(UInt32), responses UInt64', "
    mixed = f"SELECT {RESPONSE_TIME_EXPR} FROM {table}(1000, 10), (NULL, 10), (2000, 30))"
    assert await _one(ch, mixed) == 1750.0  # (1000*10 + 2000*30) / 40
    only_null = f"SELECT {RESPONSE_TIME_EXPR} FROM {table}(NULL, 10))"
    assert await _one(ch, only_null) is None
