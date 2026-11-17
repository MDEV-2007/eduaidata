# ADR-0001: Independent repository and deployment

Status: Accepted (mandated by project brief)

## Context
IlmIldizi (Django) is the learning product and source of truth. EduIntelligence must be
able to serve other sources and become a separate commercial product. Shared databases or
code would couple release cycles and widen the blast radius of a breach.

## Decision
Separate git repository, database, credentials, Docker Compose project and deployment.
Integration only through approved data contracts. No shared Python packages with
IlmIldizi; the export adapter that runs inside IlmIldizi lives in the IlmIldizi repo and
is owned there.

## Consequences
+ Independent scaling, security boundary, product identity.
- Some duplication (auth, UI components). Accepted.
