# Telegram Off-site Archival

Code: `apps/api/src/eduintel/backup/telegram.py` (Bot API client), `archival.py`
(upload, verify, resume, fetch, index, retention), `bot.py` (commands, notifications),
`scheduler.py` (runs it all in the `backup` container).

## Transport (verified 2026-11-17, core.telegram.org)

| Transport | Upload | Download | Verdict |
|-----------|--------|----------|---------|
| Bot API | 50 MB per `sendDocument` | 20 MB per `getFile` | **selected**: token only, HTTPS, no extra service |
| Local Bot API Server | 2000 MB | unlimited | needs a self-hosted server and api_id/api_hash; not needed at 19 MiB chunks |
| MTProto (user client) | 2–4 GB | unlimited | needs a phone-number session; higher account risk |

Bot limits are not Premium limits. Chunks are **19 MiB** (`EI_BACKUP_CHUNK_MIB`), below
the 20 MB download limit, so every part can be downloaded back for verification and
restore. `deleteMessage` only works on messages younger than **48 hours**, so old
archives cannot be deleted by the bot (see Retention).

## Setup

1. Create a **private** channel. Add the bot as an **administrator** with "Post
   messages" permission.
2. In `.env`: `TELEGRAM_BOT_TOKEN` (or `EI_TELEGRAM_BOT_TOKEN`) and `CHAT_ID` (or
   `EI_TELEGRAM_CHAT_ID`, the `-100…` channel id).
3. For commands: `EI_TELEGRAM_ADMIN_IDS=<your numeric Telegram user id>` (comma
   separated), then send `/start` to the bot in a private chat.
4. Check: `docker compose exec backup eduintel backup telegram-check` (fails if the
   channel is public).

The token and keys never leave the machine: the token is only in request URLs (httpx
logging is silenced, errors are re-raised without URLs); encryption keys are never
uploaded.

## Lifecycle (extratask.md §11.4)

1. Backup v2 produces verified local chunks (`local_verified`).
2. Each chunk is uploaded in order with caption
   `#eibk <backup_id> part i/N sha256 <hash>` (no personal data).
3. Each uploaded chunk is **downloaded back** and its size and SHA-256 compared; message
   id and file id are stored in the registry.
4. When every chunk verifies, `<backup_id>.index.json` (outer manifest + message/file
   ids) is uploaded and the backup becomes `archived`.
5. Local retention may then remove older local copies (only archived ones).

Failures: the backup stays `local_verified`, the local copy is kept, and the next
scheduler tick (every 15 min) or `eduintel backup archive pending` resumes: verified
chunks are skipped, uploaded-but-unverified chunks are verified, chunks that fail
verification are forgotten and uploaded again.

## Commands

CLI (in the backup container):

```bash
eduintel backup archive <id|pending>     # upload + verify
eduintel backup fetch <id>               # download chunks back, verify checksums
eduintel backup import-index <file>      # rebuild registry entry from an index file
eduintel backup restore <id> --mode scratch   # fetches from Telegram first if needed
```

Bot (private chat, admins only): `/backup`, `/status`, `/history`,
`/restore <id>` (asks for `/restore <id> confirm`; runs a **scratch drill only** —
replacing live data is possible only on the machine with the CLI flag), `/help`.

## Notifications

Sent to the admins (or the channel when no admin id is set), at most every 6 hours per
kind: backup verified/archived, backup or upload failed, archive incomplete, disk
critical, no verified backup for 48 h, restore drill result. No learner data, keys or
tokens. External-disk notifications come with the external disk integration.

## Retention

Targets: 7 daily, 4 weekly, 12 monthly (`EI_TELEGRAM_KEEP_*`), newest backup per bucket,
the newest archive always kept. Because the Bot API cannot delete messages older than
48 hours, archives beyond the target are **reported** (`/status`) and never deleted
automatically; delete them by hand in Telegram if ever needed, never the last verified one.

## Recovery when the machine is lost

1. Install the project, put the key file(s) back (offline copy).
2. From the channel, save the newest `<id>.index.json`.
3. `eduintel backup import-index <id>.index.json`, then
   `eduintel backup restore <id> --mode replace --i-understand-this-overwrites-live-data`
   (chunks are downloaded and verified automatically).
