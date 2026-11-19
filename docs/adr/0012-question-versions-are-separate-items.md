# ADR 0012: Question versions are separate items, never merged automatically

Status: Accepted (2026-11-19, owner decision on integration audit finding M5)

## Context

IlmIldizi versions question content (eduexport v1.3.0 / v1.5.0, G4). A question's
`question_version` changes only when its content hash changes: body, type, options and
their correctness, matching pairs, accepted answers, sub-questions, grouped-item key,
reference answer, image, audio, points. Answers given before versioning existed carry
`question_version = NULL`.

The integration audit (M5) noted that a question whose content never changed is still
split into two items: answers from before versioning (NULL, stored as version 0) and
answers after `backfill_question_versions` (version 1). Merging them would enlarge the
sample, but nothing proves the pre-versioning content equals version 1: a question edited
before G4 left no trace.

## Decision

1. A change of a question's content or answer key creates a new item / version in
   EduIntelligence. Item key: `item_id(question_id, version)`; version NULL/0 is the
   question id itself, every other version `uuid5(question_id, "v<version>")`.
2. Old and new versions are stored and analysed separately: silver keeps
   `question_version` per answer, gold `question_cells_v2` has one row per
   (question, version, period), Rasch calibration has one item per version.
3. Versions are never merged automatically, including version 0 (before versioning)
   with version 1. No heuristic (same text, same key, small diff) may merge them.
4. A merge, if ever wanted, is an explicit, documented, reversible analysis decision
   (a research view over named versions), never a change to stored items.

## Consequences

- Statistics are never mixed across wording or key changes; a re-keyed question does not
  inherit its old difficulty or discrimination.
- Samples per item are smaller right after an edit and for questions answered both
  before and after G4; reports show per-version counts and apply the usual minimum-
  sample suppression per version.
- `question_key` stays stable, so consumers that ignore versions are unaffected.
- Tests: `tests/test_content_versions.py` (item ids per version, version 0 vs 1 kept
  apart, edited versions separate in gold).
