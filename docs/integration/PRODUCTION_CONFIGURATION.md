# Production configuration — IlmIldizi export ↔ EduIntelligence

Each step below is a separate, explicitly authorized action. Nothing here is done yet.
Never paste a secret into chat, tickets, git or logs; generate it where it is used.

## 0. Preconditions

- IlmIldizi production runs a `main` that contains django-test-bot PR #6 (`0653503`:
  manifest, field allowlist, rate limit). Check on the server, read-only:
  `curl -s -o /dev/null -w '%{http_code}\n' https://ilmildizi.uz/api/eduexport/v1/manifest`
  → `404` while keys are unset (also `404` on an image without the export app — so also
  confirm the image's commit: `docker inspect` / `git -C /opt/ilmildizi log -1 --format=%h`).
- EduIntelligence local stack runs `main` with MFA on (`EI_REQUIRE_MFA_FOR_PRIVILEGED=true`)
  and two enrolled reviewers with `dataset:promote`.
- Fresh backup on both sides; EduIntelligence scratch restore `passed`.

## 1. Generate the key (on the IlmIldizi server, never elsewhere)

```bash
python3 -c "import secrets; print('eduintel-' + secrets.token_hex(4) + ':' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # pseudonym secret
```

The first prints `key_id:secret` (secret ≥ 32 chars). The pseudonym secret must never change
afterwards (changing it changes every learner pseudonym).

## 2. IlmIldizi `/opt/ilmildizi/.env` (append; do not echo values)

```
EDUEXPORT_KEYS=<key_id>:<secret>
EDUEXPORT_PSEUDONYM_SECRET=<pseudonym secret>
EDUEXPORT_ALLOWED_IPS=<public IPv4 of the EduIntelligence PC>   # or leave empty, see §5
EDUEXPORT_IS_SYNTHETIC=False
EDUEXPORT_RATE_LIMIT_PER_MINUTE=300
```

Apply with the documented backend deploy (AGENTS.md): `docker compose up -d --build --no-deps web`
then `docker compose exec nginx nginx -s reload`. The web start runs `migrate` — confirm first
with `python manage.py showmigrations --plan | grep '\[ \]'` that nothing unexpected is pending.
Verify: unsigned `GET /api/eduexport/v1/manifest` now returns `401`.

## 3. Hand over the credential

Transfer `key_id:secret` to the EduIntelligence PC by a channel the data owner approves (not
chat or e-mail in clear). Delete any temporary copy.

## 4. EduIntelligence `.env` (stack folder)

```
EI_EDUEXPORT_URL=https://ilmildizi.uz
EI_EDUEXPORT_KEY_ID=<key_id>
EI_EDUEXPORT_SECRET=<secret>
EI_EDUEXPORT_SOURCE_ID=<id of the real "IlmIldizi eduexport" data source>
EI_EDUEXPORT_REAL_DATA_APPROVED=false        # stays false until step 7 of the checklist
```

Restrict the file to the user (`icacls .env /inheritance:r /grant:r "$env:USERNAME:(R,W)"`) and
recreate `api` and `worker`. Settings → Synchronization must then show "Real source configured,
not approved".

## 5. Network restriction

`EDUEXPORT_ALLOWED_IPS` matches the client IP taken from nginx `X-Real-IP`. A home connection
usually has a changing IP; options, in order of preference: (a) a static IP from the provider,
(b) a small VPN/WireGuard with a fixed egress IP, (c) no IP allowlist, relying on HMAC + TLS +
rate limit + audit (owner must accept this in writing).

## 6. Key rotation

Add `new_id:new_secret` beside the old key on IlmIldizi, deploy, switch EduIntelligence, confirm
one probe, remove the old key, deploy. Revocation = remove the key and deploy.

## 7. Activation order

See `docs/REAL_DATA_ACTIVATION_READINESS.md` §11: contracts approved by a second person →
`EI_EDUEXPORT_REAL_DATA_APPROVED=true` → `eduintel sync probe --limit 100` → one manual run →
second-person gold approval → scheduler. Each is a separate approval.
