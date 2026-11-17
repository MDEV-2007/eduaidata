# Deployment

Status: deployment tooling is ready; **nothing has been deployed**. Production deployment
needs the decisions in [PRODUCTION_READINESS.md](PRODUCTION_READINESS.md) (hosting
location, domain, legal gate) and explicit approval.

EduIntelligence is deployed independently of IlmIldizi (ADR-0001): its own host or at least
its own Compose project, database, secrets and domain.

## Host requirements (v1, single host — ADR-0004)

- Linux, Docker Engine + Compose v2, 4 vCPU, 16 GB RAM, 200 GB SSD (current memory limits
  in `docker-compose.prod.yml` add up to ~16 GB).
- Data location: per docs/DATA_GOVERNANCE.md §7 personal data of Uzbek citizens may have to
  stay on servers in Uzbekistan — decide before choosing the provider.
- Only ports 80/443 open. Prometheus/Grafana bind to 127.0.0.1 (reach them via SSH tunnel).

## First install

```bash
git clone <repo> /opt/edu-intelligence && cd /opt/edu-intelligence
cp .env.example .env    # fill every CHANGE_ME; EI_ENVIRONMENT=production; EI_COOKIE_SECURE=true
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # EI_DATA_ENCRYPTION_KEY
# TLS: put fullchain.pem and privkey.pem into infrastructure/nginx/certs/
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
docker compose exec api eduintel create-superadmin --email <admin email> --name "<name>"
docker compose --profile monitoring up -d prometheus grafana   # optional, recommended
```

The API refuses to start in production without `EI_DATA_ENCRYPTION_KEY` and
`EI_COOKIE_SECURE=true`. API docs at `/api/docs` are disabled in production; the external
EduAPI reference at `/api/public/docs` stays available.

Certificates: obtain with certbot (webroot `infrastructure/nginx/acme`, served at
`/.well-known/acme-challenge/`) and reload nginx after renewal:

```bash
docker compose exec nginx nginx -s reload
```

## Updates

Manual, approval-gated GitHub Actions workflow `.github/workflows/deploy.yml`
(`workflow_dispatch`, environment `production` with required reviewers). It backs up
first, checks out the requested tag, rebuilds and waits for `/ready`. Manual equivalent:

```bash
cd /opt/edu-intelligence
scripts/backup.sh
git fetch --tags && git checkout --detach <tag>
EI_CODE_VERSION=$(git rev-parse --short HEAD) docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Database migrations run automatically in the one-shot `migrate` service before `api` and
`worker` start (Alembic, then ClickHouse). Migrations are reviewed in pull requests;
destructive ones must say so in the PR and be preceded by a backup (the workflow always
takes one).

## Rollback

1. `git checkout --detach <previous tag>` and redeploy.
2. If a migration must be undone: restore the pre-deploy backup with
   `scripts/restore.sh <archive> --replace` (docs/BACKUP_RESTORE.md), then replay deletion
   requests received since.

## Required GitHub secrets (environment `production`)

`DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_PATH`. No application secrets live
in GitHub; they stay in the server's `.env`.
