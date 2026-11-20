# IlmIldizi → EduIntelligence go-live runbook

> **Superseded** for production credentials and deployment by
> [integration/PRODUCTION_CONFIGURATION.md](integration/PRODUCTION_CONFIGURATION.md). In
> particular, the web container reads `backend/.env` (not the root `.env`), and production may
> run a candidate image through an override file, so do not rebuild `web` to load credentials.
> The legal gate below still applies.

State (2026-11-18): everything is prepared up to the real-data switch.

| Step | Status |
|------|--------|
| eduexport implemented (IlmIldizi `feat/eduexport`, contract v1.1.0, 12 tests, full suite green) | done |
| PR `feat/eduexport` → `main` in IlmIldizi | opened after the final G1 verification; not merged |
| Secrets generated: `.env` (`EI_EDUEXPORT_*`) and `.local/ilmildizi-server-eduexport.env` (server lines) | done, never committed |
| EduIntelligence org `IlmIldizi`, source `ilmildizi-eduexport` (type platform, api_pull), contracts v1.1.0 | registered as **draft** (`legal_basis: pending`) |
| Sync guard | `EI_EDUEXPORT_REAL_DATA_APPROVED=false`: the worker refuses to pull (verified) |
| Legal gate (DATA_GOVERNANCE.md §7) | **open — owner** |

## 1. Deploy eduexport to IlmIldizi production (owner, on the server)

1. Merge the `feat/eduexport` PR into `main` after CI passes (never deploy the branch
   itself; the server must only ever pull `main`).
2. Append the lines from `.local/ilmildizi-server-eduexport.env` to `/opt/ilmildizi/.env`.
   Keep an offline copy of `EDUEXPORT_PSEUDONYM_SECRET`; then delete the local file.
3. Before deploying, confirm the server is on `main` and will receive the merge
   (in 2026-11 the server once ran a feature branch):

   ```bash
   cd /opt/ilmildizi && git branch --show-current     # must print: main
   git fetch origin main && git cat-file -e origin/main:backend/eduexport/migrations/0001_initial.py && echo merged
   # (works for merge, squash and rebase merges)
   ```

   Run IlmIldizi's own backup first (`deploy/scripts/backup.sh`). The only migration is
   `eduexport/0001` (creates one new table, no change to existing tables).
4. Backend deploy (AGENTS.md; the `web` command runs `manage.py migrate` before gunicorn):

   ```bash
   cd /opt/ilmildizi && \
   git pull origin main && \
   docker compose up -d --build --no-deps web && \
   docker compose exec nginx nginx -s reload
   ```

5. Check: an unsigned request must be refused:
   `curl -s -o /dev/null -w "%{http_code}\n" https://ilmildizi.uz/api/eduexport/v1/labels` → `401`.

The endpoint returns data only to signed requests; nothing is pulled before section 3.

## 2. Legal gate (owner — cannot be replaced by an engineering switch)

Each item documented and kept with the project records:

- [ ] Law "On Personal Data" (ZRU-547) reviewed by a lawyer, incl. data localization.
- [ ] Legal basis per data category; controller/processor roles.
- [ ] Parental/guardian consent model for learners under 18.
- [ ] Data processing agreement IlmIldizi ↔ EduIntelligence.
- [ ] Hosting location decision (IlmIldizi on Contabo; EduIntelligence local).
- [ ] State personal-data register entry, if required.
- [ ] Privacy notice shown to IlmIldizi users updated.

## 3. Switch on real data (after step 2)

1. New contract version 1.1.1 for both datasets with the actual `legal_basis`
   (`consent` / `contract` / `public_task`) — register it on source `ilmildizi-eduexport`.
2. A **second** administrator approves both contracts (author cannot approve a real
   source's contract).
3. `.env`: `EI_EDUEXPORT_REAL_DATA_APPROVED=true`; recreate the worker:
   `docker compose up -d --no-deps --force-recreate worker`.
4. First pull: `docker compose exec worker eduintel sync run` (then every 6 h).
5. Review the import jobs, then approve the new gold version in Datasets — analytics show
   nothing before that approval.
6. Run a backup and a scratch restore drill; check Backups & Storage.

## Rollback

`EI_EDUEXPORT_REAL_DATA_APPROVED=false` + recreate worker stops pulling. On IlmIldizi,
removing `EDUEXPORT_KEYS` from `.env` and restarting `web` disables the endpoint (404).
Imported data can be removed per learner through the deletions feed, or entirely by
deleting the source's silver rows and gold versions.
