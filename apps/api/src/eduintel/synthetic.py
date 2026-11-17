"""Seeded synthetic assessment data (docs/DATA_GOVERNANCE.md section 8).

Learners and questions follow a 1PL (Rasch) response model so downstream statistics are
plausible, but nothing here describes real people. Output is always uploaded through a
``synthetic`` data source, so every derived row is flagged ``is_synthetic``.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

SUBJECTS = ("math", "physics", "english")
REGIONS = ("TAS", "SAM", "FER", "AND", "BUX")
QUESTIONS_PER_SUBJECT = 40
QUESTIONS_PER_ATTEMPT = 20
TOPICS_PER_SUBJECT = 5
SUBJECT_NAMES = {"math": "Mathematics", "physics": "Physics", "english": "English"}
TOPIC_NAMES = {
    "math": ("Algebra", "Geometry", "Functions", "Probability", "Arithmetic"),
    "physics": ("Mechanics", "Electricity", "Optics", "Thermodynamics", "Waves"),
    "english": ("Grammar", "Vocabulary", "Reading", "Listening", "Writing"),
}


@dataclass(frozen=True, slots=True)
class SyntheticFile:
    path: Path
    dataset: str
    record_count: int
    sha256: str


def _age_band(grade: int) -> str:
    return "12-14" if grade <= 8 else "15-17"


def _month_start(start: date, offset: int) -> date:
    month = start.month - 1 + offset
    return date(start.year + month // 12, month % 12 + 1, 1)


def item_difficulties(seed: int) -> dict[tuple[str, int], float]:
    """Ground-truth Rasch difficulties the generator uses (for calibration validation)."""
    rng = random.Random(seed)
    return {(s, q): rng.gauss(0.0, 1.0) for s in SUBJECTS for q in range(QUESTIONS_PER_SUBJECT)}


def generate(
    out_dir: Path,
    *,
    seed: int = 7,
    learners: int = 400,
    months: int = 6,
    start: date = date(2026, 1, 1),
) -> list[SyntheticFile]:
    rng = random.Random(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    difficulty = {
        (s, q): rng.gauss(0.0, 1.0) for s in SUBJECTS for q in range(QUESTIONS_PER_SUBJECT)
    }
    attempts_path = out_dir / "assessment_attempts.jsonl"
    responses_path = out_dir / "question_responses.jsonl"
    attempt_count = response_count = 0

    with (
        attempts_path.open("w", encoding="utf-8") as attempts_out,
        responses_path.open("w", encoding="utf-8") as responses_out,
    ):
        for learner in range(learners):
            pseudonym = hashlib.sha256(f"synthetic:{seed}:{learner}".encode()).hexdigest()
            grade = rng.choice((9, 10, 11))
            region = rng.choice(REGIONS)
            ability = rng.gauss(0.0, 1.0)
            for month in range(months):
                period = _month_start(start, month)
                for _ in range(rng.randint(0, 3)):
                    subject = rng.choice(SUBJECTS)
                    theta = ability + 0.08 * month
                    day = period.replace(day=rng.randint(1, 28))
                    kind = rng.choice(("practice", "practice", "mock"))
                    attempt_key = f"syn-{seed}-{attempt_count}"
                    questions = rng.sample(range(QUESTIONS_PER_SUBJECT), QUESTIONS_PER_ATTEMPT)
                    correct = incorrect = unanswered = duration = 0
                    for q in questions:
                        p = 1.0 / (1.0 + math.exp(-(theta - difficulty[(subject, q)])))
                        rt = max(3000, int(rng.gauss(45_000, 15_000)))
                        duration += rt
                        if rng.random() < 0.04:
                            outcome: bool | None = None
                            unanswered += 1
                        else:
                            outcome = rng.random() < p
                            correct += outcome
                            incorrect += not outcome
                        response = {
                            "attempt_key": attempt_key,
                            "question_key": f"{subject}-q{q}",
                            "subject_key": subject,
                            "topic_key": f"{subject}-t{q % TOPICS_PER_SUBJECT}",
                            "learner_pseudonym": pseudonym,
                            "is_correct": outcome,
                            "response_time_ms": rt,
                            "response_date": day.isoformat(),
                        }
                        responses_out.write(json.dumps(response) + "\n")
                        response_count += 1
                    attempt: dict[str, Any] = {
                        "attempt_key": attempt_key,
                        "learner_pseudonym": pseudonym,
                        "assessment_key": f"{subject}-{kind}-{period:%Y-%m}",
                        "subject_key": subject,
                        "grade_level": grade,
                        "assessment_type": kind,
                        "assessment_date": day.isoformat(),
                        "question_count": QUESTIONS_PER_ATTEMPT,
                        "correct_count": correct,
                        "incorrect_count": incorrect,
                        "unanswered_count": unanswered,
                        "total_score": correct,
                        "normalized_score": round(100 * correct / QUESTIONS_PER_ATTEMPT, 2),
                        "completion_duration_s": duration // 1000,
                        "age_band": _age_band(grade),
                        "region_code": region,
                    }
                    attempts_out.write(json.dumps(attempt) + "\n")
                    attempt_count += 1

    files = []
    for path, dataset, count in (
        (attempts_path, "assessment_attempts", attempt_count),
        (responses_path, "question_responses", response_count),
    ):
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        files.append(SyntheticFile(path, dataset, count, sha))
    labels: dict[str, list[dict[str, str]]] = {
        "subject": [{"key": s, "label": SUBJECT_NAMES[s]} for s in SUBJECTS],
        "topic": [
            {"key": f"{s}-t{t}", "label": TOPIC_NAMES[s][t]}
            for s in SUBJECTS
            for t in range(TOPICS_PER_SUBJECT)
        ],
        "question": [
            {"key": f"{s}-q{q}", "label": f"{SUBJECT_NAMES[s]} Q{q + 1}"}
            for s in SUBJECTS
            for q in range(QUESTIONS_PER_SUBJECT)
        ],
        "assessment": [
            {
                "key": f"{s}-{kind}-{_month_start(start, m):%Y-%m}",
                "label": f"{SUBJECT_NAMES[s]} {kind} {_month_start(start, m):%Y-%m}",
            }
            for s in SUBJECTS
            for kind in ("practice", "mock")
            for m in range(months)
        ],
    }
    (out_dir / "labels.json").write_text(json.dumps(labels, indent=2), encoding="utf-8")
    manifest = [
        {
            "file": f.path.name,
            "dataset": f.dataset,
            "record_count": f.record_count,
            "sha256": f.sha256,
            "is_synthetic": True,
            "contract_version": "1.0.0",
        }
        for f in files
    ]
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return files
