"""Gold layer build with small-cell suppression (docs/DATA_GOVERNANCE.md section 3,
docs/ANALYTICS_METRICS.md).

One gold dataset version = one build of all cell tables for an (organization,
is_synthetic) pair. Rows are kept per version: the newest *approved* version stays
published while a newer build awaits review; everything else is deleted after a build.

A cell is suppressed when it describes fewer than ``k`` learners (or attempts, when the
source sends no learner pseudonyms). Suppressed cells keep their key and nothing else.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import clickhouse_connect

from eduintel.core.config import Settings

GOLD_DATASET = "assessment_analytics"
SILVER_TABLES = frozenset({"assessment_attempts", "question_responses"})
_SYNC = {"mutations_sync": 2}
_SCOPE = "organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool}"

_BUCKETS = ", ".join(
    f"toUInt32(countIf(least(intDiv(toUInt32(normalized_score), 10), 9) = {i}))" for i in range(10)
)
_SUPPRESS = "if(learners > 0, learners, n) < {k:UInt32} AS suppressed"
_LEARNERS = "uniqExactIf(learner_pseudonym, learner_pseudonym IS NOT NULL) AS learners"

_ATTEMPT_MEASURES = f"""
    count() AS n,
    {_LEARNERS},
    {_SUPPRESS},
    sum(toFloat64(normalized_score)) AS s,
    sum(toFloat64(normalized_score) * toFloat64(normalized_score)) AS s2,
    sum(toUInt64(question_count)) AS qt,
    sum(toUInt64(unanswered_count)) AS ut,
    sum(toFloat64(completion_duration_s)) AS dur,
    [{_BUCKETS}] AS buckets
"""

_ATTEMPT_VALUES = """
    suppressed,
    if(suppressed, NULL, toUInt32(if(learners > 0, learners, n))),
    if(suppressed, NULL, toUInt32(n)),
    if(suppressed, NULL, s),
    if(suppressed, NULL, s2),
    if(suppressed, NULL, qt),
    if(suppressed, NULL, ut)
"""

PERFORMANCE_SQL = f"""
INSERT INTO ei_gold.performance_cells
SELECT organization_id, is_synthetic, {{version:UInt32}}, subject_id, grade_level,
       assessment_type, period, {_ATTEMPT_VALUES}, if(suppressed, [], buckets), now64(3)
FROM (
    SELECT organization_id, is_synthetic, subject_id, grade_level, assessment_type,
           toStartOfMonth(assessment_date) AS period, {_ATTEMPT_MEASURES}
    FROM ei_silver.assessment_attempts FINAL
    WHERE {_SCOPE}
    GROUP BY organization_id, is_synthetic, subject_id, grade_level, assessment_type, period
)
"""

ASSESSMENT_SQL = f"""
INSERT INTO ei_gold.assessment_cells
SELECT organization_id, is_synthetic, {{version:UInt32}}, assessment_id, subject_id,
       assessment_type, period, {_ATTEMPT_VALUES}, if(suppressed, NULL, dur),
       if(suppressed, [], buckets), now64(3)
FROM (
    SELECT organization_id, is_synthetic, assessment_id, any(subject_id) AS subject_id,
           any(assessment_type) AS assessment_type,
           toStartOfMonth(assessment_date) AS period, {_ATTEMPT_MEASURES}
    FROM ei_silver.assessment_attempts FINAL
    WHERE {_SCOPE}
    GROUP BY organization_id, is_synthetic, assessment_id, period
)
"""

_RESPONSE_MEASURES = """
    count() AS n,
    countIf(r.is_correct = true) AS c,
    countIf(r.is_correct = false) AS i,
    countIf(r.is_correct IS NULL) AS u,
    uniqExactIf(r.learner_pseudonym, r.learner_pseudonym IS NOT NULL) AS learners,
    if(learners > 0, learners, n) < {k:UInt32} AS suppressed
"""

_RESPONSE_VALUES = """
    suppressed,
    if(suppressed, NULL, toUInt32(if(learners > 0, learners, n))),
    if(suppressed, NULL, toUInt32(n)),
    if(suppressed, NULL, toUInt32(c)),
    if(suppressed, NULL, toUInt32(i)),
    if(suppressed, NULL, toUInt32(u))
"""

# Responses carry no grade/assessment type: they come from the attempt. Responses whose
# attempt is not (yet) in silver are left out of topic cells.
TOPIC_SQL = f"""
INSERT INTO ei_gold.topic_cells
SELECT organization_id, is_synthetic, {{version:UInt32}}, subject_id, topic_id, grade_level,
       assessment_type, period, {_RESPONSE_VALUES}, now64(3)
FROM (
    SELECT r.organization_id AS organization_id, r.is_synthetic AS is_synthetic,
           r.subject_id AS subject_id, r.topic_id AS topic_id,
           a.grade_level AS grade_level, a.assessment_type AS assessment_type,
           toStartOfMonth(r.response_date) AS period, {_RESPONSE_MEASURES}
    FROM ei_silver.question_responses AS r FINAL
    INNER JOIN (
        SELECT attempt_id, grade_level, assessment_type
        FROM ei_silver.assessment_attempts FINAL
        WHERE {_SCOPE}
    ) AS a ON a.attempt_id = r.attempt_id
    WHERE r.organization_id = {{org:UUID}} AND r.is_synthetic = {{synthetic:Bool}}
    GROUP BY organization_id, is_synthetic, subject_id, topic_id, grade_level,
             assessment_type, period
)
"""

# Discrimination: item-total point-biserial correlation (uncorrected), from 50 responses.
QUESTION_SQL = f"""
INSERT INTO ei_gold.question_cells
SELECT organization_id, is_synthetic, {{version:UInt32}}, question_id, subject_id, topic_id,
       period, {_RESPONSE_VALUES},
       if(suppressed, NULL, toUInt32(median_rt)),
       if(suppressed OR n < 50 OR isNaN(disc), NULL, toFloat32(disc)),
       now64(3)
FROM (
    SELECT r.organization_id AS organization_id, r.is_synthetic AS is_synthetic,
           r.question_id AS question_id, any(r.subject_id) AS subject_id,
           any(r.topic_id) AS topic_id, toStartOfMonth(r.response_date) AS period,
           {_RESPONSE_MEASURES},
           quantileExact(0.5)(r.response_time_ms) AS median_rt,
           corr(toFloat64(ifNull(r.is_correct, false)), toFloat64(a.normalized_score)) AS disc
    FROM ei_silver.question_responses AS r FINAL
    LEFT JOIN (
        SELECT attempt_id, normalized_score
        FROM ei_silver.assessment_attempts FINAL
        WHERE {_SCOPE}
    ) AS a ON a.attempt_id = r.attempt_id
    WHERE r.organization_id = {{org:UUID}} AND r.is_synthetic = {{synthetic:Bool}}
    GROUP BY organization_id, is_synthetic, question_id, period
)
SETTINGS join_use_nulls = 1
"""

# Response-time histogram upper bounds (ms), log-like; the last bucket is open-ended.
RT_BOUNDS_MS = (2_000, 5_000, 10_000, 20_000, 40_000, 60_000, 120_000, 300_000, 600_000)


def _rt_buckets() -> str:
    edges = (0, *RT_BOUNDS_MS)
    parts = [
        f"countIf(r.response_time_ms >= {lo} AND r.response_time_ms < {hi})"
        for lo, hi in zip(edges, RT_BOUNDS_MS, strict=False)
    ]
    parts.append(f"countIf(r.response_time_ms >= {RT_BOUNDS_MS[-1]})")
    return "[" + ", ".join(parts) + "]"


# G4: one item per (question, content version); version 0 = answered before versioning.
# Also carries the timed-response count and histogram so medians can be merged across
# months with the right weights (only measured times count; G1).
QUESTION_V2_SQL = f"""
INSERT INTO ei_gold.question_cells_v2
SELECT organization_id, is_synthetic, {{version:UInt32}}, question_id, question_version,
       subject_id, topic_id, period, {_RESPONSE_VALUES},
       if(suppressed, NULL, toUInt32(timed)),
       if(suppressed, [], arrayMap(x -> toUInt32(x), rt_buckets)),
       if(suppressed, NULL, toUInt32(median_rt)),
       if(suppressed OR n < 50 OR isNaN(disc), NULL, toFloat32(disc)),
       now64(3)
FROM (
    SELECT r.organization_id AS organization_id, r.is_synthetic AS is_synthetic,
           r.question_id AS question_id, ifNull(r.question_version, 0) AS question_version,
           any(r.subject_id) AS subject_id, any(r.topic_id) AS topic_id,
           toStartOfMonth(r.response_date) AS period,
           {_RESPONSE_MEASURES},
           countIf(r.response_time_ms IS NOT NULL) AS timed,
           {_rt_buckets()} AS rt_buckets,
           quantileExact(0.5)(r.response_time_ms) AS median_rt,
           corr(toFloat64(ifNull(r.is_correct, false)), toFloat64(a.normalized_score)) AS disc
    FROM ei_silver.question_responses AS r FINAL
    LEFT JOIN (
        SELECT attempt_id, normalized_score
        FROM ei_silver.assessment_attempts FINAL
        WHERE {_SCOPE}
    ) AS a ON a.attempt_id = r.attempt_id
    WHERE r.organization_id = {{org:UUID}} AND r.is_synthetic = {{synthetic:Bool}}
    GROUP BY organization_id, is_synthetic, question_id, question_version, period
)
SETTINGS join_use_nulls = 1
"""

# Distinct active learners per month plus one whole-range row (period 1970-01-01), across
# all subjects, grades and assessment types. Learners are counted, never listed.
ACTIVITY_SQL = """
INSERT INTO ei_gold.activity_cells
SELECT organization_id, is_synthetic, {version:UInt32}, period, suppressed,
       if(suppressed, NULL, toUInt32(if(learners > 0, learners, n))),
       if(suppressed, NULL, toUInt32(n)), now64(3)
FROM (
    SELECT organization_id, is_synthetic, toStartOfMonth(assessment_date) AS period,
           count() AS n,
           uniqExactIf(learner_pseudonym, learner_pseudonym IS NOT NULL) AS learners,
           if(learners > 0, learners, n) < {k:UInt32} AS suppressed
    FROM ei_silver.assessment_attempts FINAL
    WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool}
    GROUP BY GROUPING SETS (
        (organization_id, is_synthetic, period), (organization_id, is_synthetic)
    )
)
"""

GOLD_TABLES: dict[str, str] = {
    "performance_cells": PERFORMANCE_SQL,
    "assessment_cells": ASSESSMENT_SQL,
    "topic_cells": TOPIC_SQL,
    "question_cells": QUESTION_SQL,  # kept for versions built before question_cells_v2
    "question_cells_v2": QUESTION_V2_SQL,
    "activity_cells": ACTIVITY_SQL,
}


async def get_async_client(settings: Settings) -> Any:
    return await clickhouse_connect.get_async_client(
        host=settings.clickhouse_host,
        port=settings.clickhouse_port,
        username=settings.clickhouse_user,
        password=settings.clickhouse_password.get_secret_value(),
        secure=settings.clickhouse_secure,
        connect_timeout=5,
        send_receive_timeout=600,
    )


@dataclass(frozen=True, slots=True)
class GoldBuild:
    table: str
    rows: int
    suppressed: int


async def build(
    client: Any,
    *,
    organization_id: uuid.UUID,
    is_synthetic: bool,
    version: int,
    k: int,
    keep_versions: set[int],
) -> list[GoldBuild]:
    """Build every cell table for ``version``, then drop versions not in ``keep_versions``
    (the new version is always kept). Idempotent for a given version."""
    params: dict[str, Any] = {
        "org": organization_id,
        "synthetic": is_synthetic,
        "version": version,
        "k": k,
        "keep": sorted(keep_versions | {version}),
    }
    results: list[GoldBuild] = []
    for table, sql in GOLD_TABLES.items():
        await client.command(
            f"ALTER TABLE ei_gold.{table} DELETE WHERE {_SCOPE} "
            "AND dataset_version = {version:UInt32}",
            parameters=params,
            settings=_SYNC,
        )
        await client.command(sql, parameters=params)
        result = await client.query(
            f"SELECT count(), countIf(suppressed) FROM ei_gold.{table} "
            f"WHERE {_SCOPE} AND dataset_version = {{version:UInt32}}",
            parameters=params,
        )
        rows, suppressed = result.result_rows[0]
        results.append(GoldBuild(table=table, rows=int(rows), suppressed=int(suppressed)))
    for table in GOLD_TABLES:
        await client.command(
            f"ALTER TABLE ei_gold.{table} DELETE WHERE {_SCOPE} "
            "AND dataset_version NOT IN {keep:Array(UInt32)}",
            parameters=params,
            settings=_SYNC,
        )
    return results


async def silver_row_count(
    client: Any, *, table: str, organization_id: uuid.UUID, is_synthetic: bool
) -> int:
    if table not in SILVER_TABLES:
        raise ValueError(f"unknown silver table {table}")
    result = await client.query(
        f"SELECT count() FROM ei_silver.{table} FINAL WHERE {_SCOPE}",
        parameters={"org": organization_id, "synthetic": is_synthetic},
    )
    return int(result.result_rows[0][0])
