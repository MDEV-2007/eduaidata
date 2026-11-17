# ADR-0011: SeaweedFS as the local S3-compatible object store

Status: Accepted (2026-11-17)

## Context
The architecture called for MinIO as the quarantine store for raw uploads. MinIO's
community container images are no longer available from Docker Hub or Quay without an
account, so a pinned, reproducible `docker compose up` is not possible with it.

## Decision
Run SeaweedFS (`chrislusf/seaweedfs`, pinned tag) with its S3 gateway as service
`objectstore`. The application talks plain S3 through the `minio` Python client, so the
store is replaceable by any S3-compatible service (managed S3, MinIO, Garage) by changing
`EI_S3_ENDPOINT` and keys only. A `local` store implementation exists for tests and
single-host development (`EI_OBJECT_STORE=local`).

Raw-upload retention is enforced by the worker cron `mark_expired_files` (deletes objects
older than `EI_UPLOAD_RETENTION_DAYS` and records `file_deleted_at`). A bucket lifecycle
rule is also set where the store supports it.

## Consequences
+ Reproducible local stack, no vendor account.
- SeaweedFS ignores bucket lifecycle rules; expiry depends on the worker running daily.
