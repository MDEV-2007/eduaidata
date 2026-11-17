# EduAI — ML Strategy

Status: Phase 5 implemented on synthetic data. Code: `apps/api/src/eduintel/modules/ml/`.

## 1. Principles

- **Purpose limit.** Models describe and forecast *groups*. No output may be used to make
  or support a decision about an individual learner (admission, grading, placement,
  discipline). The inference API takes a hypothetical profile and has no learner lookup.
- **Approved data only.** Training reads silver, and only a silver version that a
  `dataset:promote` holder approved for ML use (Datasets page → silver → Approve). If the
  data changes between request and run, the run stops (`insufficient_data`).
- **Not good enough → not trained.** Minimum data per task (below); otherwise the version
  ends as `insufficient_data` with the reason.
- **Synthetic stays synthetic.** Models trained on synthetic data are flagged and their
  predictions say so; they are never presented as real education results.
- **Separation of duties.** ML Engineers train; Platform/Super Admins approve and deploy.
  For real data the approver must differ from the trainer.

## 2. Lifecycle

```text
request (model:train) → queued → training (worker) → trained | insufficient_data | failed
  → review (model:approve): approve | reject
  → deploy (model:approve; previous deployment of the same task is retired)
  → inference (gold:read, deployed versions only)
```

Approval is refused when the model does not beat its baseline, when a subgroup error
disparity is flagged, or when calibration did not converge.

## 3. Registry (`ml_model_versions`)

Per version: task, version number, algorithm, training dataset version IDs (lineage),
parameters, metrics, evaluation (baseline, candidates, split, leakage checks, bias),
artifact key + SHA-256, code version, trainer, reviewer, training/approval/deployment
status and timestamps. Artifacts live in the object store under `models/…` (outside the
upload expiry prefix) and are checksum-verified before loading.

**MLflow** stays deferred (ADR-0007): it is added with the first model trained on real,
approved data, when experiment tracking across many runs is needed. The registry above
covers every field ai.md 9.4 requires.

## 4. Task: question calibration (Rasch)

- Model: Rasch (1PL), marginal maximum likelihood via EM, 41-point quadrature over a
  N(0, 1) ability prior (which fixes the scale). Persons are attempts; unanswered items
  are treated as not presented.
- Per subject; needs ≥ 200 attempts and items with ≥ 30 responses.
- Outputs per item: difficulty `b`, standard error, infit and outfit mean-squares
  (acceptable 0.7–1.3), response count; per subject EAP reliability. Person abilities are
  computed only in memory for fit statistics and are never stored.
- Validation: on generator data (which is Rasch by construction) recovered difficulties
  correlate > 0.95 with the true ones (test `test_rasch_recovers_generator_difficulties`).
- The deployed calibration feeds Question Intelligence (`irt_difficulty`,
  `calibration_status`).
- 2PL/3PL are not implemented: they need far more responses per item than the current
  data supports. Revisit with real data volumes.

## 5. Task: performance prediction

- Target: an attempt's normalized score (0–100).
- Features (all from strictly earlier attempts of the same learner and subject): prior
  attempt count, prior mean score, last score, days since last attempt, prior completion
  rate; plus grade, subject, assessment type. The pseudonym is never a feature.
- Split: temporal — the last month with data is the test set.
- Candidates: linear regression, random forest, histogram gradient boosting; the lowest
  test RMSE wins. Metrics: MAE, RMSE, R².
- Baseline: the learner's prior mean score in the subject. A model that does not beat
  it cannot be approved.
- Leakage checks recorded: history-only features, temporal split, no identifier features,
  feature–target correlations.
- Bias check: test MAE per grade, age band and region (groups with ≥ k rows); a group with
  MAE > 1.25 × overall is flagged and blocks approval.
- Minimums: 50 learners with repeat attempts, 500 training rows, 100 test rows.
- Prediction interval: 10th–90th percentile of test residuals.

## 6. Scale limits

Training loads at most `EI_ML_MAX_TRAINING_ROWS` (default 1,000,000) rows, using a
deterministic hash sample of learners when silver is larger.

## 7. Not yet built

Learning-pattern analysis (clustering, PCA), 2PL/3PL IRT, scheduled retraining, drift
monitoring, MLflow — see docs/BACKLOG.md.
