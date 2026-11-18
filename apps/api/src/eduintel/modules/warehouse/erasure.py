"""Erase a learner's rows from bronze and silver (deletion requests from a source).

Gold holds only k-suppressed aggregates (no pseudonyms) and is rebuilt from silver on the
next build; already approved gold versions keep their anonymous aggregates. Encrypted
backups age out under the backup retention policy (docs/DATA_GOVERNANCE.md).
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from eduintel.modules.warehouse.canonical import PSEUDONYM_PATTERN

_TABLES = (
    "ei_bronze.assessment_attempts",
    "ei_silver.assessment_attempts",
    "ei_bronze.question_responses",
    "ei_silver.question_responses",
)
_PSEUDONYM = re.compile(PSEUDONYM_PATTERN)


async def erase_learners(
    clickhouse: Any, *, organization_id: uuid.UUID, source_id: uuid.UUID, pseudonyms: list[str]
) -> int:
    valid = sorted({p for p in pseudonyms if _PSEUDONYM.fullmatch(p)})
    if not valid:
        return 0
    for table in _TABLES:
        await clickhouse.command(
            f"ALTER TABLE {table} DELETE WHERE organization_id = {{org:UUID}} "
            "AND source_id = {src:UUID} AND learner_pseudonym IN {p:Array(String)}",
            parameters={"org": organization_id, "src": source_id, "p": valid},
            settings={"mutations_sync": 2},
        )
    return len(valid)


async def invalidate_records(
    clickhouse: Any,
    *,
    organization_id: uuid.UUID,
    source_id: uuid.UUID,
    attempt_ids: list[uuid.UUID],
    answers: list[tuple[uuid.UUID, uuid.UUID]],
) -> int:
    """Remove attempts (with their answers) and single answers that the source has
    invalidated (eduexport v1.2.0). One mutation per table per call; gold drops them on
    the next build. A record that becomes valid again is re-sent by the change feed."""
    attempts = sorted(set(attempt_ids))
    pairs = sorted(set(answers))
    scope = "organization_id = {org:UUID} AND source_id = {src:UUID}"
    params: dict[str, Any] = {"org": organization_id, "src": source_id}
    if attempts:
        for table in _TABLES:
            await clickhouse.command(
                f"ALTER TABLE {table} DELETE WHERE {scope} AND attempt_id IN {{a:Array(UUID)}}",
                parameters={**params, "a": attempts},
                settings={"mutations_sync": 2},
            )
    if pairs:
        for table in ("ei_bronze.question_responses", "ei_silver.question_responses"):
            await clickhouse.command(
                f"ALTER TABLE {table} DELETE WHERE {scope} AND "
                "(attempt_id, question_id) IN {p:Array(Tuple(UUID, UUID))}",
                parameters={**params, "p": pairs},
                settings={"mutations_sync": 2},
            )
    return len(attempts) + len(pairs)
