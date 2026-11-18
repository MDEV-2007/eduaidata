"""Canonical (source-agnostic) dataset definitions. Mirrors docs/DATA_DICTIONARY.md and
ClickHouse migration 0002. Contracts map source fields onto these columns."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ColumnKind(StrEnum):
    UUID = "uuid"
    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    DATE = "date"


class CanonicalDataset(StrEnum):
    ASSESSMENT_ATTEMPTS = "assessment_attempts"
    QUESTION_RESPONSES = "question_responses"


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    kind: ColumnKind
    required: bool = True
    minimum: float | None = None
    maximum: float | None = None
    allowed: frozenset[str] | None = None
    pattern: str | None = None


@dataclass(frozen=True, slots=True)
class SumRule:
    """sum(parts) must equal total (built-in data-quality rule)."""

    parts: tuple[str, ...]
    total: str


@dataclass(frozen=True, slots=True)
class DatasetSpec:
    name: CanonicalDataset
    columns: tuple[Column, ...]
    natural_key: tuple[str, ...]
    sum_rules: tuple[SumRule, ...] = field(default_factory=tuple)

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns)


PSEUDONYM_PATTERN = r"^[a-f0-9]{64}$"
K = ColumnKind

DATASETS: dict[CanonicalDataset, DatasetSpec] = {
    CanonicalDataset.ASSESSMENT_ATTEMPTS: DatasetSpec(
        name=CanonicalDataset.ASSESSMENT_ATTEMPTS,
        columns=(
            Column("attempt_id", K.UUID),
            Column("learner_pseudonym", K.STRING, required=False, pattern=PSEUDONYM_PATTERN),
            Column("assessment_id", K.UUID),
            Column("subject_id", K.UUID),
            Column("grade_level", K.INTEGER, minimum=0, maximum=12),
            Column(
                "assessment_type",
                K.STRING,
                allowed=frozenset({"practice", "mock", "exam", "diagnostic", "other"}),
            ),
            Column("assessment_date", K.DATE),
            Column("question_count", K.INTEGER, minimum=1, maximum=65535),
            Column("correct_count", K.INTEGER, minimum=0, maximum=65535),
            Column("incorrect_count", K.INTEGER, minimum=0, maximum=65535),
            Column("unanswered_count", K.INTEGER, minimum=0, maximum=65535),
            Column("total_score", K.NUMBER, minimum=0),
            Column("normalized_score", K.NUMBER, minimum=0, maximum=100),
            Column("completion_duration_s", K.INTEGER, minimum=0, maximum=21600),
            Column(
                "age_band",
                K.STRING,
                required=False,
                allowed=frozenset({"<12", "12-14", "15-17", "18-24", "25+"}),
            ),
            Column("region_code", K.STRING, required=False, pattern=r"^[A-Z0-9-]{2,12}$"),
            # Source change sequence (eduexport v1.2.0, G2): newer revisions win in silver.
            Column("source_revision", K.INTEGER, required=False, minimum=0),
            # Test content version at attempt start (eduexport v1.3.0, G4).
            Column("assessment_version", K.INTEGER, required=False, minimum=0),
        ),
        natural_key=("attempt_id",),
        sum_rules=(
            SumRule(("correct_count", "incorrect_count", "unanswered_count"), "question_count"),
        ),
    ),
    CanonicalDataset.QUESTION_RESPONSES: DatasetSpec(
        name=CanonicalDataset.QUESTION_RESPONSES,
        columns=(
            Column("attempt_id", K.UUID),
            Column("question_id", K.UUID),
            Column("subject_id", K.UUID),
            Column("topic_id", K.UUID, required=False),
            Column("learner_pseudonym", K.STRING, required=False, pattern=PSEUDONYM_PATTERN),
            Column("is_correct", K.BOOLEAN, required=False),
            Column("response_time_ms", K.INTEGER, required=False, minimum=0, maximum=21_600_000),
            Column("response_date", K.DATE),
            Column("source_revision", K.INTEGER, required=False, minimum=0),
            # Question content version the answer was graded against (G4).
            Column("question_version", K.INTEGER, required=False, minimum=0),
        ),
        natural_key=("attempt_id", "question_id"),
    ),
}

# Lineage/tenant columns added by the pipeline to every bronze/silver row.
SYSTEM_COLUMNS = (
    "organization_id",
    "source_id",
    "import_job_id",
    "is_synthetic",
    "ingested_at",
    "ingest_version",
)
