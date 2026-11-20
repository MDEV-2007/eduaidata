"""Read-only probe of an eduexport source: the safe first contact with a new (real) source.

It fetches the manifest and ONE small page of ``labels``, ``assessment_attempts`` and
``question_responses``, then runs exactly the import validation (field allowlist, types,
quality rules, PII detectors) on those records **in memory**. It writes nothing: no
import job, no cursor, no warehouse row, no object-store file. Only counts leave this
module, never record content.

The approval gate still applies: a non-synthetic source is refused unless
``EI_EDUEXPORT_REAL_DATA_APPROVED`` is set, because even a small page is real personal data.
For a real source the caller records one audit entry (metadata only).
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from eduintel.core.config import Settings
from eduintel.modules.data_sources.contract_spec import ContractSpec
from eduintel.modules.data_sources.models import ContractStatus, DataContract, DataSource
from eduintel.modules.ingestion.validation import RawChunk, _scalar, validate_chunk
from eduintel.modules.sync.client import EduExportClient, EduExportError
from eduintel.modules.sync.engine import RECORD_DATASETS, SyncError, _check_manifest

MAX_PROBE_LIMIT = 500
# Unknown field names come from the source; report a bounded, truncated list only.
MAX_REPORTED_NAMES = 20
MAX_NAME_CHARS = 64
# Fields the IlmIldizi export never fills; a value there means the source leaks data it
# was not supposed to send (contract G3 / data minimization).
MUST_BE_EMPTY = {"assessment_attempts": ("age_band", "region_code")}


async def _active_specs(
    session: AsyncSession, source_id: uuid.UUID
) -> dict[tuple[str, str], ContractSpec]:
    rows = await session.execute(
        select(DataContract.dataset, DataContract.version, DataContract.spec).where(
            DataContract.source_id == source_id,
            DataContract.status == ContractStatus.ACTIVE.value,
        )
    )
    return {(d, v): ContractSpec.model_validate(s) for d, v, s in rows.all()}


def _chunk(records: list[dict[str, Any]], declared: set[str]) -> RawChunk:
    chunk = RawChunk(1, [], [])
    for row_no, obj in enumerate(records, start=1):
        record = {}
        nested = False
        for key, value in obj.items():
            raw, ok = _scalar(value)
            nested = nested or not ok
            record[str(key)] = raw
        chunk.unknown_fields |= set(record) - declared
        if nested:
            chunk.structural_errors.setdefault("json:nested_value", []).append(row_no)
        else:
            chunk.records.append(record)
            chunk.row_numbers.append(row_no)
    return chunk


def _profile(
    dataset: str, records: list[dict[str, Any]], spec: ContractSpec, *, real: bool
) -> dict[str, Any]:
    declared = {f.name for f in spec.fields}
    chunk = _chunk(records, declared)
    result = validate_chunk(chunk, spec, uuid.UUID(int=0))  # in memory only
    nulls = Counter(k for r in records for k, v in r.items() if v is None and k in declared)
    unknown = sorted(chunk.unknown_fields)
    leaked = [
        name
        for name in (MUST_BE_EMPTY.get(dataset, ()) if real else ())
        if any(r.get(name) not in (None, "") for r in records)
    ]
    return {
        "received": len(records),
        "accepted": result.accepted.height,
        "rejected_by_rule": {rule: len(rows) for rule, rows in result.rejections.items()},
        "unknown_fields": [n[:MAX_NAME_CHARS] for n in unknown[:MAX_REPORTED_NAMES]],
        "unknown_field_count": len(unknown),
        "missing_declared_fields": sorted(
            f.name
            for f in spec.fields
            if f.required and records and all(f.name not in r for r in records)
        ),
        "pii_hits": result.pii_hits,
        "null_share": {k: round(n / len(records), 3) for k, n in sorted(nulls.items())}
        if records
        else {},
        "must_be_empty_but_filled": leaked,
    }


async def probe_source(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    client: EduExportClient,
    source_id: uuid.UUID,
    *,
    limit: int = 100,
) -> dict[str, Any]:
    """Returns a report of counts. Raises ``SyncError`` when the gate refuses."""
    limit = min(max(limit, 1), MAX_PROBE_LIMIT)
    async with sessionmaker() as session:
        source = await session.get(DataSource, source_id)
        if source is None or not source.is_active:
            raise SyncError("data source missing or inactive")
        if not source.is_synthetic and not settings.eduexport_real_data_approved:
            raise SyncError(
                "refusing to probe real learner data: EI_EDUEXPORT_REAL_DATA_APPROVED is not set"
            )
        specs = await _active_specs(session, source_id)
        session.expunge(source)

    def guard() -> None:
        if not source.is_synthetic and not settings.eduexport_real_data_approved:
            raise SyncError("approval gate closed during the probe")

    client.guard = guard
    report: dict[str, Any] = {
        "source": {"name": source.name, "is_synthetic": source.is_synthetic},
        "limit": limit,
        "writes": "none",
        "datasets": {},
        "problems": [],
    }
    try:
        manifest = await client.manifest()
        _check_manifest(manifest, source)
        report["manifest"] = {
            "contract_version": manifest.contract_version,
            "datasets": sorted(manifest.datasets),
        }
    except (EduExportError, SyncError) as exc:
        code = getattr(exc, "code", "incompatible")
        report["problems"].append(f"manifest: {code}: {str(exc)[:200]}")
        return report

    for dataset in ("labels", *RECORD_DATASETS):
        try:
            page = await client.page(dataset, limit=limit)
        except EduExportError as exc:
            report["problems"].append(f"{dataset}: {exc.code}")
            continue
        if page.is_synthetic != source.is_synthetic:
            report["problems"].append(f"{dataset}: is_synthetic does not match the source")
            continue
        entry: dict[str, Any] = {
            "contract_version": page.contract_version,
            "received": len(page.records),
            "has_more": page.has_more,
        }
        if dataset in RECORD_DATASETS:
            spec = specs.get((dataset, page.contract_version))
            if spec is None:
                report["problems"].append(
                    f"{dataset}: no active contract for version {page.contract_version}"
                )
            else:
                entry.update(_profile(dataset, page.records, spec, real=not source.is_synthetic))
                if (
                    entry["unknown_fields"]
                    or entry["pii_hits"]
                    or entry["must_be_empty_but_filled"]
                ):
                    report["problems"].append(f"{dataset}: fields or PII outside the contract")
                if entry["rejected_by_rule"]:
                    report["problems"].append(f"{dataset}: records fail validation rules")
        report["datasets"][dataset] = entry
    return report
