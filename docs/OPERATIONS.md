# Operations

## Monitoring

| Signal | Where |
|--------|-------|
| Metrics | API `/metrics` (internal), worker `:9101`; Prometheus + Grafana via `docker compose --profile monitoring up -d` (127.0.0.1:9090 / :3001) |
| Dashboard | Grafana → EduIntelligence (requests, p95 latency, import jobs, import duration, data freshness, inference latency) |
| Alerts | `infrastructure/monitoring/alerts.yml`: ApiDown, WorkerDown, HighServerErrorRate, SlowApi, ImportFailures, StaleData, GoldAwaitingReview, SlowInference. Route them with Alertmanager (not bundled) to the admins' channel. |
| Errors | Sentry when `EI_SENTRY_DSN` is set (bodies, cookies, auth headers and user data are stripped before sending) |
| Logs | JSON on stdout (`docker compose logs`), rotated by the json-file driver in production; tokens, emails and phone numbers are redacted |
| Health | `/health` (process up), `/ready` (PostgreSQL + ClickHouse reachable) — internal only |

Metric labels never carry personal data (route templates, status codes, organization IDs).

## Runbook

| Alert | First steps |
|-------|-------------|
| ApiDown / WorkerDown | `docker compose ps`; `docker compose logs --tail 200 api` (or `worker`); check disk (`df -h`) and memory |
| HighServerErrorRate | Sentry issue; `docker compose logs api \| grep '"level": "ERROR"'`; `/ready` |
| ImportFailures | Ingestion page → failed job → report `error_code`. Data problems (unknown fields, PII, rejections) go back to the source; `internal_error` → fix cause, then Retry |
| StaleData | source stopped sending: check the source's last failed sync and contact its owner |
| GoldAwaitingReview | a reviewer with `dataset:promote` approves or rejects on the Datasets page |
| SlowApi / SlowInference | check ClickHouse load (`system.processes`); scale API replicas |

## Routine tasks

| Task | Frequency | Command |
|------|-----------|---------|
| Backup | daily (cron) | `scripts/backup.sh` + copy off-host |
| Restore drill | monthly, after migrations | `scripts/restore.sh <archive> --scratch` |
| Dependency scan | weekly (CI) | `pip-audit`, `npm audit` |
| Certificate renewal | automatic (certbot) | then `docker compose exec nginx nginx -s reload` |
| Review API keys | quarterly | API management page: revoke unused, rotate old |
| Review role assignments | quarterly | Users & Roles page; audit log |
