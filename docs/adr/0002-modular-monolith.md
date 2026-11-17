# ADR-0002: Modular monolith backend (FastAPI)

Status: Proposed

## Context
Brief requires Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, Pydantic. Team is small;
microservices would add network, deployment and consistency costs with no current load
justification.

## Decision
One Python package `eduintel` with modules (identity, organizations, data_sources,
contracts, ingestion, governance, quality, datasets, warehouse, analytics, audit, ...).
Deployed as two processes from one image: `api` (Uvicorn) and `worker`.
Module rules: own tables, expose a `service.py` interface, no cross-module table access,
routers contain no business logic. Tooling: uv (deps/lock), ruff (lint/format), mypy
`--strict`, pytest.

## Consequences
+ Simple deploy, shared transactions, easy refactor.
+ A module can be extracted later because boundaries are explicit.
- Discipline needed; enforce with import-linter contracts in CI.
