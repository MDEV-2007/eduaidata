# EduIntelligence Desktop — operations

Day-to-day running of the desktop installation. Server operations stay in
[OPERATIONS.md](OPERATIONS.md); backups in [BACKUP_STRATEGY.md](BACKUP_STRATEGY.md) and
[DISASTER_RECOVERY.md](DISASTER_RECOVERY.md).

All commands run in the stack folder with both compose files. Define them once per
PowerShell session:

```powershell
cd C:\EduIntelligence\stack
function dc { docker compose -f docker-compose.yml -f docker-compose.desktop.yml @args }
```

## 1. What runs where

| Piece | Where | Starts how | Stops how |
|---|---|---|---|
| PostgreSQL, ClickHouse, Redis, object store, API, nginx | Docker (`eduintel` project) | Docker restart policy; scheduled task; **Start services** | `dc stop` |
| Worker (scheduler tick every 10 min + at start-up, sync, ML jobs) | Docker | same | Settings / tray **Stop worker** |
| Backup scheduler | Docker (`backup` service) | same | `dc stop backup` |
| Desktop app | `%LOCALAPPDATA%\Programs\EduIntelligence` | user | tray **Quit** |
| Scheduled task `\EduIntelligence\EnsureStack` | Task Scheduler, current user | sign-in (+1 min) and every 6 h | Settings toggle, or uninstall |

Closing or quitting the app never stops a job. Stopping the worker mid-run marks the run
`interrupted`; the next tick after the worker returns retries it.

## 2. Logs and where to look

| What | Where |
|---|---|
| Job and worker events | **Logs** page (from `job_events`, redacted, retention in Settings) |
| One run in detail | **Synchronization → Job history →** run (steps, events) |
| Scheduled task / ensure mode | `%APPDATA%\EduIntelligence\logs\ensure-stack.log` (rotates once at 1 MiB) |
| Task Scheduler result | `schtasks /Query /TN "\EduIntelligence\EnsureStack" /V /FO LIST` (Last Result) |
| Container output | `dc logs --tail 200 api` (or `worker`, `nginx`, `backup`) |
| Container health | **System Monitor**, or `dc ps` |

`--ensure-stack` exit codes (also the task's Last Result):

| Code | Meaning | Action |
|---|---|---|
| 0 | Services up, API answering | — |
| 2 | Stack folder not configured or invalid | Settings → Choose stack folder… |
| 3 | Docker did not answer within 5 min | Enable "Start Docker Desktop when you sign in"; check WSL 2 |
| 4 | `docker compose up` failed | `dc up -d --no-build --no-recreate` by hand and read the error; images missing means the stack was never built (§4) |
| 5 | API did not answer within 3 min | `dc ps`, `dc logs --tail 200 api` |
| 1 | Unexpected error | Last lines of `ensure-stack.log` |

## 3. Troubleshooting

- **Connection lost banner that does not clear.** Read the diagnosis line; it names the
  missing or unhealthy container. `dc ps`, then `dc logs --tail 200 <service>`.
- **Run queued, never starts.** Worker stopped: start it. A queued run that no worker picks
  up within 15 minutes is recorded `interrupted`.
- **Heartbeat stale (> 3 min) while a run shows running.** `dc logs --tail 200 worker`.
  After 15 minutes without a heartbeat the next tick marks the run `interrupted`; nothing
  else needs cleaning up. Restart the worker only if the logs show it hung.
- **Every run blocked.** Expected until the approval gate passes. The reason codes are on
  the Synchronization page; see [ILMILDIZI_GO_LIVE.md](ILMILDIZI_GO_LIVE.md). Do not set
  `EI_EDUEXPORT_REAL_DATA_APPROVED` to get past it.
- **Port conflict on start.** Another program uses `HTTP_PORT`. Change `HTTP_PORT` in
  `.env`, `dc up -d` (this recreates nginx), then choose the stack folder again in the app
  so it reads the new port.
- **Disk filling up.** System Monitor shows the app-data drive; `docker system df` shows
  Docker's disk. Backups and model artifacts are the large items; see backup retention in
  [BACKUP_STRATEGY.md](BACKUP_STRATEGY.md#schedule-and-retention).

## 4. Updating

Two independent parts:

1. **App:** install the new `EduIntelligence-Setup-<version>.exe` over the old one. Settings,
   logs and the scheduled task are kept.
2. **Services:** only by hand, never by the app or the task:

   ```powershell
   dc exec backup eduintel backup run --kind manual
   git pull
   dc up -d --build
   ```

   The `migrate` step in the stack applies database migrations (additive only). A worker
   restarted mid-job is recovered as `interrupted` and retried.

## 5. Release validation (clean Windows)

Before handing out a new installer, run on a clean Windows VM or Windows Sandbox
(never on a PC that holds a stack you care about):

```powershell
powershell -ExecutionPolicy Bypass -File apps\desktop\scripts\validate-install.ps1 -Installer .\EduIntelligence-Setup-<version>.exe
```

It checks: silent per-user install (no machine-wide key), packaged UI, no task before opt-in,
window security self-test, `--ensure-stack` exit 2 without a stack, the scheduled task after
the manual opt-in step (installed exe, `--ensure-stack`, least privilege, logon + 6 h
triggers), reinstall keeps settings and the task, uninstall removes program and task and keeps
`%APPDATA%\EduIntelligence`. `-SkipManual` skips the task step. Exit code 0 means all passed.

With Docker installed on the VM, also: build a synthetic stack (§2 of
[DESKTOP_INSTALLATION.md](DESKTOP_INSTALLATION.md)), stop it (`dc stop`), sign out and in,
and confirm the task brought it back (`ensure-stack.log` ends with exit code 0).

## 6. Removing everything

Uninstalling keeps data on purpose. To remove it as well, after confirming you have a backup
you no longer need (this deletes every database, model and backup in the stack and cannot be
undone):

```powershell
dc down --volumes
Remove-Item -Recurse "$env:APPDATA\EduIntelligence"
```

Then delete the stack folder.
