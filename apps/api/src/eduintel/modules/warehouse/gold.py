"""Gold layer rebuild with small-cell suppression (docs/DATA_GOVERNANCE.md section 3).

A gold cell is suppressed when it describes fewer than ``k`` learners (or attempts, when
the source sends no learner pseudonyms). Suppressed cells keep their key but carry no
values: no counts, no scores, no distribution.

Rebuilds are per (organization, is_synthetic); synthetic and real data never share rows.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import clickhouse_connect

from eduintel.core.config import Settings

_SYNC = {"mutations_sync": 2}

_BUCKETS = ", ".join(
    f"toUInt32(countIf(least(intDiv(toUInt32(normalized_score), 10), 9) = {i}))" for i in range(10)
)

STUDENT_PERFORMANCE_SQL = f"""
INSERT INTO ei_gold.student_performance
SELECT
    organization_id, is_synthetic, subject_id, grade_level, assessment_period, suppressed,
    if(suppressed, NULL, toUInt32(attempts)),
    if(suppressed, NULL, toFloat32(avg_score)),
    if(suppressed, NULL, toFloat32(median_score)),
    if(suppressed, [], distribution),
    if(suppressed OR prev_suppressed OR prev_avg = 0, NULL,
       toFloat32((avg_score - prev_avg) / prev_avg)),
    if(suppressed, NULL, toFloat32(avg_score - 1.96 * sd / sqrt(attempts))),
    if(suppressed, NULL, toFloat32(avg_score + 1.96 * sd / sqrt(attempts))),
    {{version:UInt32}},
    now64(3)
FROM (
    SELECT *,
        lagInFrame(avg_score, 1, 0) OVER w AS prev_avg,
        lagInFrame(suppressed, 1, true) OVER w AS prev_suppressed
    FROM (
        SELECT
            organization_id, is_synthetic, subject_id, grade_level,
            toStartOfMonth(assessment_date) AS assessment_period,
            count() AS attempts,
            uniqExactIf(learner_pseudonym, learner_pseudonym IS NOT NULL) AS learners,
            if(learners > 0, learners, attempts) < {{k:UInt32}} AS suppressed,
            avg(normalized_score) AS avg_score,
            quantileExact(0.5)(normalized_score) AS median_score,
            stddevSamp(normalized_score) AS sd,
            [{_BUCKETS}] AS distribution
        FROM ei_silver.assessment_attempts FINAL
        WHERE organization_id = {{org:UUID}} AND is_synthetic = {{synthetic:Bool}}
        GROUP BY organization_id, is_synthetic, subject_id, grade_level, assessment_period
    )
    WINDOW w AS (PARTITION BY subject_id, grade_level ORDER BY assessment_period
                 ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)
)
"""

# Discrimination: item-total point-biserial correlation (uncorrected: the item is part of
# the total). Only reported from 50 responses; proper IRT calibration is Phase 5.
QUESTION_INTELLIGENCE_SQL = """
INSERT INTO ei_gold.question_intelligence
SELECT
    organization_id, is_synthetic, question_id, subject_id, topic_id, period, suppressed,
    if(suppressed, NULL, toUInt32(n)),
    if(suppressed, NULL, toFloat32(correct / n)),
    if(suppressed, NULL, toFloat32(incorrect / n)),
    if(suppressed, NULL, toFloat32(unanswered / n)),
    if(suppressed OR n < 50 OR isNaN(disc), NULL, toFloat32(disc)),
    if(suppressed, NULL, toUInt32(median_rt)),
    if(suppressed OR n < 50, 'insufficient_data', 'uncalibrated'),
    {version:UInt32},
    now64(3)
FROM (
    SELECT
        r.organization_id AS organization_id,
        r.is_synthetic AS is_synthetic,
        r.question_id AS question_id,
        any(r.subject_id) AS subject_id,
        any(r.topic_id) AS topic_id,
        toStartOfMonth(r.response_date) AS period,
        count() AS n,
        countIf(r.is_correct = true) AS correct,
        countIf(r.is_correct = false) AS incorrect,
        countIf(r.is_correct IS NULL) AS unanswered,
        uniqExactIf(r.learner_pseudonym, r.learner_pseudonym IS NOT NULL) AS learners,
        if(learners > 0, learners, n) < {k:UInt32} AS suppressed,
        quantileExact(0.5)(r.response_time_ms) AS median_rt,
        corr(toFloat64(ifNull(r.is_correct, false)), toFloat64(a.normalized_score)) AS disc
    FROM ei_silver.question_responses AS r FINAL
    LEFT JOIN (
        SELECT attempt_id, normalized_score
        FROM ei_silver.assessment_attempts FINAL
        WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool}
    ) AS a ON a.attempt_id = r.attempt_id
    WHERE r.organization_id = {org:UUID} AND r.is_synthetic = {synthetic:Bool}
    GROUP BY organization_id, is_synthetic, question_id, period
)
SETTINGS join_use_nulls = 1
"""

SILVER_TABLES = frozenset({"assessment_attempts", "question_responses"})

GOLD_TABLES = {
    "student_performance": STUDENT_PERFORMANCE_SQL,
    "question_intelligence": QUESTION_INTELLIGENCE_SQL,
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


async def rebuild(
    client: Any,
    *,
    table: str,
    organization_id: uuid.UUID,
    is_synthetic: bool,
    version: int,
    k: int,
) -> GoldBuild:
    if table not in GOLD_TABLES:
        raise ValueError(f"unknown gold table {table}")
    params = {"org": organization_id, "synthetic": is_synthetic, "version": version, "k": k}
    await client.command(
        f"ALTER TABLE ei_gold.{table} DELETE "
        "WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool}",
        parameters=params,
        settings=_SYNC,
    )
    await client.command(GOLD_TABLES[table], parameters=params)
    result = await client.query(
        f"SELECT count(), countIf(suppressed) FROM ei_gold.{table} "
        "WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool}",
        parameters=params,
    )
    rows, suppressed = result.result_rows[0]
    return GoldBuild(table=table, rows=int(rows), suppressed=int(suppressed))


async def silver_row_count(
    client: Any, *, table: str, organization_id: uuid.UUID, is_synthetic: bool
) -> int:
    if table not in SILVER_TABLES:
        raise ValueError(f"unknown silver table {table}")
    result = await client.query(
        f"SELECT count() FROM ei_silver.{table} FINAL "
        "WHERE organization_id = {org:UUID} AND is_synthetic = {synthetic:Bool}",
        parameters={"org": organization_id, "synthetic": is_synthetic},
    )
    return int(result.result_rows[0][0])
