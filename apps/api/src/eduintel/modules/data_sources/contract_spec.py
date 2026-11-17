"""Data contract specification (docs/DATA_CONTRACTS.md) and its validation rules."""

from __future__ import annotations

import re
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from eduintel.modules.warehouse.canonical import DATASETS, CanonicalDataset, ColumnKind

FieldType = Literal["string", "integer", "number", "boolean", "date"]
Classification = Literal["P0", "P1", "P2", "P3", "P4"]

# Field names that indicate direct identifiers. Contracts may not declare them at all
# (docs/DATA_GOVERNANCE.md section 2), whatever their claimed classification.
FORBIDDEN_NAME_RE = re.compile(
    r"(^|_)(first_?name|last_?name|full_?name|name|surname|phone|mobile|email|e_mail|"
    r"telegram|tg_id|username|login|password|passwd|address|street|passport|pinfl|inn|"
    r"birth_?date|dob|ip_?address|device_?id|photo)($|_)"
)

# Which source types may feed which canonical column kind.
_COMPATIBLE: dict[ColumnKind, frozenset[str]] = {
    ColumnKind.UUID: frozenset({"string"}),
    ColumnKind.STRING: frozenset({"string"}),
    ColumnKind.INTEGER: frozenset({"integer"}),
    ColumnKind.NUMBER: frozenset({"number", "integer"}),
    ColumnKind.BOOLEAN: frozenset({"boolean"}),
    ColumnKind.DATE: frozenset({"date"}),
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class FieldSpec(_Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    type: FieldType
    required: bool = True
    classification: Classification = Field(alias="class")
    destination: str
    transform: Literal["none", "uuid5"] = "none"
    pattern: str | None = Field(default=None, max_length=200)
    min: float | None = None
    max: float | None = None
    enum: list[str] | None = Field(default=None, max_length=100)


class BetweenRule(_Strict):
    type: Literal["between"]
    field: str
    min: float
    max: float


class SumEqualsRule(_Strict):
    type: Literal["sum_equals"]
    fields: list[str] = Field(min_length=2)
    equals: str


QualityRule = Annotated[BetweenRule | SumEqualsRule, Field(discriminator="type")]


class Delivery(_Strict):
    format: Literal["csv", "jsonl"]
    max_file_mb: int = Field(ge=1, le=2048)


class ContractSpec(_Strict):
    contract: CanonicalDataset
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    legal_basis: Literal["pending", "consent", "contract", "public_task"]
    delivery: Delivery
    natural_key: list[str] = Field(min_length=1)
    fields: list[FieldSpec] = Field(min_length=1, max_length=200)
    quality_rules: list[QualityRule] = Field(default_factory=list)
    retention: str = Field(pattern=r"^[a-z0-9_]{2,40}$")

    @model_validator(mode="after")
    def _check(self) -> ContractSpec:
        errors = contract_errors(self)
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def field(self, name: str) -> FieldSpec:
        return next(f for f in self.fields if f.name == name)


def _field_errors(spec: ContractSpec) -> list[str]:
    dataset = DATASETS[spec.contract]
    errors: list[str] = []
    for f in spec.fields:
        if f.classification == "P4":
            errors.append(f"field '{f.name}' is class P4 (sensitive) and cannot be transferred")
        if FORBIDDEN_NAME_RE.search(f.name):
            errors.append(f"field '{f.name}' looks like a direct identifier and is not allowed")
        column = dataset.column(f.destination)
        if column is None:
            errors.append(f"field '{f.name}': unknown destination '{f.destination}'")
            continue
        if f.type not in _COMPATIBLE[column.kind]:
            errors.append(f"field '{f.name}': type {f.type} cannot feed {column.kind} column")
        if f.transform == "uuid5" and column.kind is not ColumnKind.UUID:
            errors.append(f"field '{f.name}': uuid5 transform requires a uuid destination")
        if column.required and not f.required:
            errors.append(f"field '{f.name}' must be required (destination is required)")
        if f.pattern is not None:
            try:
                re.compile(f.pattern)
            except re.error:
                errors.append(f"field '{f.name}': invalid pattern")
    return errors


def contract_errors(spec: ContractSpec) -> list[str]:
    dataset = DATASETS[spec.contract]
    names = [f.name for f in spec.fields]
    destinations = [f.destination for f in spec.fields]
    errors: list[str] = []
    if len(set(names)) != len(names):
        errors.append("duplicate field names")
    if len(set(destinations)) != len(destinations):
        errors.append("duplicate destinations")
    errors.extend(_field_errors(spec))

    mapped = set(destinations)
    for column in dataset.columns:
        if column.required and column.name not in mapped:
            errors.append(f"required column '{column.name}' is not mapped")

    key_destinations = set()
    for key in spec.natural_key:
        if key not in names:
            errors.append(f"natural_key field '{key}' is not declared")
        else:
            key_destinations.add(spec.field(key).destination)
    if not errors and key_destinations != set(dataset.natural_key):
        errors.append(f"natural_key must map to {', '.join(dataset.natural_key)}")

    for rule in spec.quality_rules:
        referenced = [rule.field] if isinstance(rule, BetweenRule) else [*rule.fields, rule.equals]
        for ref in referenced:
            if ref not in mapped:
                errors.append(f"quality rule references unmapped column '{ref}'")
    return errors


class ContractParseError(ValueError):
    pass


def parse_contract(text: str) -> ContractSpec:
    if len(text) > 200_000:
        raise ContractParseError("contract document too large")
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ContractParseError("invalid YAML") from exc
    if not isinstance(raw, dict):
        raise ContractParseError("contract must be a mapping")
    try:
        return ContractSpec.model_validate(raw)
    except ValidationError as exc:
        messages = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
        raise ContractParseError("; ".join(messages)) from exc
