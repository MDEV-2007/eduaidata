# ADR-0005: Identifiers removed at source; Bronze is quarantine

Status: Proposed

## Context
The brief forbids moving names, phones, Telegram IDs, emails etc. into the warehouse and
warns that pseudonymization is not anonymization. If raw identifiers ever reach
EduIntelligence, it becomes responsible for protecting them.

## Decision
- Sources strip direct identifiers and compute
  `learner_pseudonym = HMAC-SHA256(secret, internal_id)` before export. The secret never
  leaves the source.
- Contracts allow-list fields; unknown fields fail the job.
- Bronze holds contract-valid rows awaiting quality/privacy checks only, is not readable
  by analytics roles, and expires after 30 days.
- A secure raw-processing zone is not built unless a source cannot comply, and only after
  legal review.

## Consequences
+ EduIntelligence never stores direct identifiers.
+ Learner deletion requires the source to send pseudonyms, which it can compute.
- Cross-source linking of the same learner is impossible by design. Accepted.
