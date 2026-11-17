# ADR-0007: MLflow and PyTorch deferred to Phase 5

Status: Proposed

## Context
Brief: MLflow only when the model lifecycle requires it; no training without enough
quality data.

## Decision
No ML dependencies before Phase 5. First models: IRT (Rasch/2PL; library choice
evaluated in Phase 5) and scikit-learn baselines. PyTorch only if a model demonstrably
beats baselines and needs it. MLflow added with the first model trained on non-synthetic
data.

## Consequences
+ Smaller images and attack surface early.
