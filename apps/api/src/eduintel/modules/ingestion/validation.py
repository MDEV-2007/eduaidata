"""Streaming file reader and vectorized (Polars) chunk validation against a contract.

Nothing here echoes source values into reports: only row numbers, field names and rule ids.
"""

from __future__ import annotations

import csv
import json
import uuid
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import polars as pl

from eduintel.modules.data_sources.contract_spec import (
    BetweenRule,
    ContractSpec,
    FieldSpec,
    SumEqualsRule,
)
from eduintel.modules.warehouse.canonical import DATASETS, Column, ColumnKind, DatasetSpec

RawValue = str | None
UUID_RE = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
MAX_SAMPLE_ROWS = 10

# Direct-identifier detectors run on every string field (docs/SECURITY.md section 2).
PII_PATTERNS: dict[str, str] = {
    "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    "phone": r"(\+\d[\d\s()-]{7,}\d)|(\b\d{2,3}[\s-]\d{3}[\s-]\d{2}[\s-]\d{2}\b)",
    "telegram": r"((^|\s)@[A-Za-z][A-Za-z0-9_]{4,31}\b)|(t\.me/)",
}


class FileFormatError(ValueError):
    pass


@dataclass(slots=True)
class RawChunk:
    first_row: int  # 1-based data row number of records[0]
    records: list[dict[str, RawValue]]
    row_numbers: list[int]
    structural_errors: dict[str, list[int]] = field(default_factory=dict)
    unknown_fields: set[str] = field(default_factory=set)


def _scalar(value: Any) -> tuple[RawValue, bool]:
    """JSON value -> raw string. Returns (value, ok); nested values are not ok."""
    if value is None:
        return None, True
    if isinstance(value, bool):
        return ("true" if value else "false"), True
    if isinstance(value, int | float | str):
        return str(value), True
    return None, False


def read_chunks(path: Path, fmt: str, declared: set[str], chunk_rows: int) -> Iterator[RawChunk]:
    if fmt == "csv":
        yield from _read_csv(path, declared, chunk_rows)
    elif fmt == "jsonl":
        yield from _read_jsonl(path, declared, chunk_rows)
    else:
        raise FileFormatError(f"unsupported format {fmt}")


def _read_csv(path: Path, declared: set[str], chunk_rows: int) -> Iterator[RawChunk]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = set(reader.fieldnames or [])
        if not header:
            raise FileFormatError("CSV has no header row")
        unknown = header - declared
        chunk = RawChunk(1, [], [], unknown_fields=set(unknown))
        for row_no, row in enumerate(reader, start=1):
            if None in row:  # more cells than header columns
                chunk.structural_errors.setdefault("csv:extra_cells", []).append(row_no)
            else:
                chunk.records.append({k: (v if v != "" else None) for k, v in row.items()})
                chunk.row_numbers.append(row_no)
            if len(chunk.records) + _err_count(chunk) >= chunk_rows:
                yield chunk
                chunk = RawChunk(row_no + 1, [], [])
        if chunk.records or chunk.structural_errors or chunk.unknown_fields:
            yield chunk


def _read_jsonl(path: Path, declared: set[str], chunk_rows: int) -> Iterator[RawChunk]:
    with path.open("r", encoding="utf-8") as handle:
        chunk = RawChunk(1, [], [])
        row_no = 0
        for line in handle:
            if not line.strip():
                continue
            row_no += 1
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                chunk.structural_errors.setdefault("json:invalid", []).append(row_no)
                obj = None
            if obj is not None and not isinstance(obj, dict):
                chunk.structural_errors.setdefault("json:not_object", []).append(row_no)
            elif isinstance(obj, dict):
                record: dict[str, RawValue] = {}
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
            if len(chunk.records) + _err_count(chunk) >= chunk_rows:
                yield chunk
                chunk = RawChunk(row_no + 1, [], [])
        if chunk.records or chunk.structural_errors or chunk.unknown_fields:
            yield chunk


def _err_count(chunk: RawChunk) -> int:
    return sum(len(v) for v in chunk.structural_errors.values())


@dataclass(slots=True)
class ChunkResult:
    accepted: pl.DataFrame  # destination columns, typed
    rejections: dict[str, list[int]]  # rule id -> row numbers
    pii_hits: dict[str, int]  # "field:detector" -> count
    total_rows: int


def _anchored(pattern: str) -> str:
    return pattern if pattern.startswith("^") else f"^(?:{pattern})$"


def _typed(raw: pl.Series, f: FieldSpec, kind: ColumnKind) -> pl.Series:
    if f.type == "integer":
        return raw.cast(pl.Int64, strict=False)
    if f.type == "number":
        return raw.cast(pl.Float64, strict=False)
    if f.type == "boolean":
        lowered = raw.str.to_lowercase()
        return (
            pl.select(
                pl.when(lowered.is_in(["true", "1"]))
                .then(True)
                .when(lowered.is_in(["false", "0"]))
                .then(False)
                .otherwise(None)
            )
            .to_series()
            .alias(raw.name)
        )
    if f.type == "date":
        return raw.str.to_date("%Y-%m-%d", strict=False)
    if kind is ColumnKind.UUID and f.transform == "none":
        return pl.select(pl.when(raw.str.contains(UUID_RE)).then(raw)).to_series().alias(raw.name)
    return raw


def _column(dataset: DatasetSpec, name: str) -> Column:
    column = dataset.column(name)
    if column is None:  # contracts are validated against the dataset on registration
        raise ValueError(f"unknown destination column {name}")
    return column


def _series_sum(series: list[pl.Series]) -> pl.Series:
    total = series[0]
    for item in series[1:]:
        total = total + item
    return total


class _Checker:
    """Accumulates per-rule rejected row numbers and a combined failure mask."""

    def __init__(self, row_numbers: list[int], structural: dict[str, list[int]]) -> None:
        self.rows = pl.Series("row", row_numbers, dtype=pl.Int64)
        self.failed = pl.Series("failed", [False] * len(row_numbers), dtype=pl.Boolean)
        self.rejections: dict[str, list[int]] = defaultdict(list)
        for rule, rows in structural.items():
            self.rejections[rule].extend(rows)

    def fail(self, rule: str, mask: pl.Series) -> None:
        mask = mask.fill_null(False)
        if mask.any():
            self.rejections[rule].extend(self.rows.filter(mask).to_list())
            self.failed = self.failed | mask

    def check_field(self, f: FieldSpec, column: Column, source: pl.Series) -> pl.Series:
        if f.required:
            self.fail(f"{f.name}:required", source.is_null())
        value = _typed(source, f, column.kind)
        self.fail(f"{f.name}:type", source.is_not_null() & value.is_null())
        if f.type in ("integer", "number"):
            for low, high in ((f.min, f.max), (column.minimum, column.maximum)):
                if low is not None:
                    self.fail(f"{f.name}:min", value < low)
                if high is not None:
                    self.fail(f"{f.name}:max", value > high)
        if f.type == "string":
            for allowed in (f.enum, column.allowed):
                if allowed is not None:
                    self.fail(f"{f.name}:enum", value.is_not_null() & ~value.is_in(list(allowed)))
            for pattern in (f.pattern, column.pattern):
                if pattern is not None:
                    self.fail(f"{f.name}:pattern", ~value.str.contains(_anchored(pattern)))
        return value

    def check_rules(
        self, dataset: DatasetSpec, spec: ContractSpec, typed: dict[str, pl.Series]
    ) -> None:
        for sum_rule in dataset.sum_rules:
            if all(p in typed for p in (*sum_rule.parts, sum_rule.total)):
                parts = _series_sum([typed[p] for p in sum_rule.parts])
                self.fail(f"rule:sum:{sum_rule.total}", parts != typed[sum_rule.total])
        for rule in spec.quality_rules:
            if isinstance(rule, BetweenRule):
                v = typed[rule.field]
                self.fail(f"rule:between:{rule.field}", (v < rule.min) | (v > rule.max))
            elif isinstance(rule, SumEqualsRule):
                parts = _series_sum([typed[p] for p in rule.fields])
                self.fail(f"rule:sum:{rule.equals}", parts != typed[rule.equals])


def _pii_hits(spec: ContractSpec, raw: pl.DataFrame) -> dict[str, int]:
    hits: dict[str, int] = {}
    for f in spec.fields:
        if f.type != "string":
            continue
        for detector, pattern in PII_PATTERNS.items():
            count = int(raw[f.name].str.contains(pattern).fill_null(False).sum())
            if count:
                hits[f"{f.name}:{detector}"] = count
    return hits


def validate_chunk(chunk: RawChunk, spec: ContractSpec, source_id: uuid.UUID) -> ChunkResult:
    dataset: DatasetSpec = DATASETS[spec.contract]
    checker = _Checker(chunk.row_numbers, chunk.structural_errors)
    total = len(chunk.records) + _err_count(chunk)
    if not chunk.records:
        return ChunkResult(pl.DataFrame(), dict(checker.rejections), {}, total)

    raw = pl.DataFrame(
        {f.name: [r.get(f.name) for r in chunk.records] for f in spec.fields},
        schema={f.name: pl.Utf8 for f in spec.fields},
    )
    typed = {
        f.destination: checker.check_field(f, _column(dataset, f.destination), raw[f.name])
        for f in spec.fields
    }
    checker.check_rules(dataset, spec, typed)

    keep = ~checker.failed
    columns: dict[str, pl.Series] = {}
    for f in spec.fields:
        series = typed[f.destination].filter(keep)
        if f.transform == "uuid5":
            series = pl.Series(
                f.destination,
                [str(uuid.uuid5(source_id, v)) if v is not None else None for v in series],
                dtype=pl.Utf8,
            )
        columns[f.destination] = series.alias(f.destination)
    return ChunkResult(pl.DataFrame(columns), dict(checker.rejections), _pii_hits(spec, raw), total)
