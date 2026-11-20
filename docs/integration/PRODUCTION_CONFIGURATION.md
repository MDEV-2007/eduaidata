# Production activation runbook — IlmIldizi export → EduIntelligence

Every numbered stage needs its own explicit approval from the owner. Secrets are generated
where they are used and never printed, pasted into chat, committed or logged.

Variable names (exact): IlmIldizi `EDUEXPORT_KEYS`, `EDUEXPORT_PSEUDONYM_SECRET`,
`EDUEXPORT_ALLOWED_IPS`, `EDUEXPORT_IS_SYNTHETIC`, `EDUEXPORT_RATE_LIMIT_PER_MINUTE`;
EduIntelligence `EI_EDUEXPORT_URL` (base URL, no path), `EI_EDUEXPORT_KEY_ID`,
`EI_EDUEXPORT_SECRET`, `EI_EDUEXPORT_SOURCE_ID`, `EI_EDUEXPORT_REAL_DATA_APPROVED`.

Current local mapping: source **IlmIldizi eduexport** (type platform, real) in organization
**IlmIldizi** (`ilmildizi`), id already in `EI_EDUEXPORT_SOURCE_ID`. Synthetic data lives in
three separate organizations and is never mixed with it.

## Stage 0 — before anything (owner)

- MFA on locally: `EI_REQUIRE_MFA_FOR_PRIVILEGED=true` in `.env`, recreate api; both reviewers
  enroll an authenticator.
- Backup + restore drill on EduIntelligence:
  `docker compose exec backup eduintel backup run --kind manual` then
  `docker compose exec backup eduintel backup restore <id> --mode scratch` → `passed`.
- IlmIldizi DB backup per its own runbook.
- Network choice for `--allowed-ips`: the PC's public IP (see `https://api.ipify.org` in a
  browser) if it is static, a VPN egress IP, or none (HMAC + TLS + rate limit only, accepted in
  writing).

## Stage 1 — production credentials (IlmIldizi server, root)

```bash
cd /opt/ilmildizi
git log -1 --format=%h                               # must contain django-test-bot 0653503 (PR #6)
curl -s https://ilmildizi.uz/api/eduexport/v1/manifest   # now: {"detail": "not found"} (export off)
curl -fsSLo /root/eduexport-server-setup.sh \
  https://raw.githubusercontent.com/MDEV-2007/eduaidata/main/scripts/eduexport-server-setup.sh
sh /root/eduexport-server-setup.sh --allowed-ips <PUBLIC_IP>     # or omit --allowed-ips
docker compose exec -T web python manage.py showmigrations --plan | grep '\[ \]' || echo "no pending migrations"
docker compose up -d --build --no-deps web && docker compose exec nginx nginx -s reload
curl -s -o /dev/null -w '%{http_code}\n' https://ilmildizi.uz/api/eduexport/v1/manifest   # 401 = enabled, unsigned refused
```

(The raw URL needs the repository to be readable from the server; otherwise copy the script
with `scp`.) The script edits `.env` (backup kept), creates the pseudonym secret once, and writes
`key_id:secret` only to `/root/eduexport-handover.txt` (mode 600). A `404` after deploy means the
running image lacks the manifest endpoint: stop and redeploy `main`.

Rotation later: `--rotate`, switch EduIntelligence (Stage 2), then `--remove-key <old id>`.

## Stage 2 — handover and local configuration (owner's PC)

Copy the handover file over SSH (`scp root@<server>:/root/eduexport-handover.txt .`), then:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\set-eduexport-credentials.ps1 -PairFile .\eduexport-handover.txt -Apply
Remove-Item .\eduexport-handover.txt
```

On the server: `shred -u /root/eduexport-handover.txt`. Approval stays `false`; Settings →
Synchronization shows "Real source configured, not approved"; the gate reason becomes
`real_data_not_approved` / `no_active_contract:*`.

## Stage 3 — real contracts (two people)

The real source has only old v1.1.0 drafts. Submit v1.5.0 with the recorded legal basis
(owner supplies the exact wording):

```powershell
foreach ($d in "assessment_attempts","question_responses") {
  (Get-Content "data\contracts\ilmildizi\$d.v1.5.0.yaml") -replace '^legal_basis: pending.*$', 'legal_basis: "<recorded legal basis>"' |
    Set-Content "$env:TEMP\$d.v1.5.0.real.yaml" -Encoding utf8
}
```

Reviewer A submits both files in Sources → IlmIldizi eduexport → Contracts; reviewer B (not
the author) approves them. Reject the obsolete v1.1.0 drafts.

## Stage 4 — real-data approval + probe

```powershell
# .env: EI_EDUEXPORT_REAL_DATA_APPROVED=true, then:
docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.desktop.yml up -d --no-deps --no-build api worker
docker compose exec -T api eduintel sync probe --limit 100
```

Exit 0 and `"problems": []` required: manifest 1.5.x, datasets present, every record accepted,
no unknown fields, no PII hits, `age_band`/`region_code` empty. Exit 1 → stop and report.

## Stage 5 — first manual sync

Desktop/console → Synchronization → **Start manual sync** (super admin; tracked as a job run,
same gate). CLI alternative: `docker compose exec -T worker eduintel sync run` (audited, not in
job history). Then: Synchronization (steps, received/imported/duplicates/rejected),
Datasets → Details (counts, suppression, contract), and a second person approves gold.
Repeat the run once: `assessment_attempts:changes` must import 0 new records (idempotency).

## Stage 6 — dashboard validation (organization IlmIldizi, Data = Real)

| Metric | API | Source |
|---|---|---|
| Active learners (distinct, monthly + total) | `/analytics/activity` | gold `activity_cells` ← silver attempts |
| Attempts, average, CI, median, score distribution, completion | `/analytics/overview` | gold `performance_cells` |
| Trends by month | `/analytics/trends` | `performance_cells` |
| Subject performance | `/analytics/subjects` | `performance_cells` + labels |
| Topic strengths/weaknesses | `/analytics/topics` | `topic_cells` ← responses |
| Question difficulty/correctness, response time | `/analytics/questions` | `question_cells_v2` (+ Rasch when deployed) |
| Assessments | `/analytics/assessments` | `assessment_cells` |
| Freshness, imports, accepted/rejected, suppressed cells | `/analytics/data-status` | PostgreSQL import jobs + gold |

"—"/unavailable = no approved version or a build without that table; suppressed cells show no
numbers. Synthetic organizations carry the Synthetic badge.

## Stage 7 — scheduler

After two clean manual runs: Synchronization → interval **48 h** (24 h if fresher data is
needed; both are well under the rate limit) → **Enable scheduler**. Monitor: Overview freshness,
job history failures (backoff 30 min → 2 h → 6 h), checkpoints moving, IlmIldizi
`eduexport: rate limited` log lines (should be none).
