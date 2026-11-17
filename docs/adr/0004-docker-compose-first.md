# ADR-0004: Docker Compose, no Kubernetes in v1

Status: Proposed

## Context
Single-VPS budget; brief says Kubernetes is not required in v1.

## Decision
Docker Compose for dev and first production. One `.env` per environment, `.env.example`
committed. Healthchecks on every service. Nginx terminates TLS.
Production deploys are manual and approval-gated (GitHub Actions environment with
required reviewer); no auto-deploy.

## Consequences
+ Low ops cost.
- Vertical scaling only; revisit when ClickHouse exceeds ~200 GB or the API needs HA.
