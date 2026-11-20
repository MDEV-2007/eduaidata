# EduIntelligence Desktop — user guide

For installation see [DESKTOP_INSTALLATION.md](DESKTOP_INSTALLATION.md); for maintenance see
[DESKTOP_OPERATIONS.md](DESKTOP_OPERATIONS.md).

## 1. What the app is

EduIntelligence Desktop is a window onto the EduIntelligence services running in Docker on
this PC. Closing the window does not stop anything: the databases, the API and the
background worker keep running, and the worker keeps its synchronization schedule even when
the app is closed or the PC was off (one catch-up run after downtime).

Every number in the app comes from the local API or from this computer. When a value is
unavailable the app says so; it never shows sample data.

## 2. Signing in

Sign in with your EduIntelligence account (the same account and MFA as the web console).
The session stays on this PC only; the app talks to the API on `127.0.0.1` and nothing
else. Viewing needs a platform admin account; changing the schedule, starting a run and
stopping the worker need a super admin.

## 3. The window and the tray

- **Close (×)** hides the window to the tray when "Keep running in the tray" is on
  (Settings). The tray icon shows the worker state.
- **Tray menu:** Open, Open synchronization, Start services…, Start worker / Stop worker
  (each asks for confirmation), Quit. **Quit** closes only the app; the worker keeps
  running.
- If the local API stops answering, a banner shows "Connection lost", what is wrong
  (for example "Docker is not running" or "the API container is unhealthy"), when the
  data on screen was last fresh, and a countdown to the next retry. The app reconnects by
  itself; **Retry now** skips the wait. On start-up without an API the connection screen
  offers **Start services** and **Choose stack folder…**.

## 4. Pages

| Page | What it shows | What you can do |
|---|---|---|
| **Overview** | Worker state, database status, this machine (CPU, memory, disk), synchronization summary (last success, next run, records imported, source), the current job with its step | — |
| **Data Center** | Storage use of PostgreSQL and ClickHouse, sources and data quality, dataset inventory, recent imports | Read only |
| **Synchronization** | Schedule, approval gate with its reasons, live run progress (step, batches, records), checkpoints per dataset, job history | Enable / pause / resume the schedule, change the interval, run now (super admin) |
| **ML Studio** | Models in this repository and every trained version | Open a model version |
| **Analytics** | Links to the research analytics built into the platform | — |
| **System Monitor** | This computer, Docker containers and their health, worker heartbeat and active jobs, recent errors | — |
| **Logs** | Structured worker and job events, filterable by severity | Read only |
| **Settings** | Desktop app behaviour, background services, synchronization, worker, storage, diagnostics | See below |

"Platform console" in the sidebar opens the full web console pages in the same window.

## 5. Synchronization

Synchronization pulls new and changed records from the IlmIldizi `eduexport` interface
every 48 hours by default. It is **off** until a super admin enables it.

- **Approval gate.** Before any network call the worker checks that a source is configured
  and active, that real learner data is approved (or the source is synthetic), and that
  every dataset has an active data contract. If not, the run is recorded as **blocked**
  with the reason (for example `real_data_not_approved`) and nothing is downloaded.
- **Run now** queues a run immediately through the same gate. Only one synchronization
  runs at a time; a second request is refused with "already running".
- **Progress.** The Synchronization page follows the active run: each step (labels, each
  dataset snapshot, `<dataset>:changes`, invalidations, deletions) with batches and
  records. Selecting a run in Job history shows that run instead.
- **Failures** are retried after 30 minutes, then 2 hours, then every 6 hours. Imported
  checkpoints only move after a successful import, so a failed or interrupted run never
  loses or duplicates data.
- **Times** are shown in this computer's local time.

## 6. Settings

- **Desktop app:** keep running in the tray, start minimized.
- **Background services:** the stack folder (chosen in a Windows folder dialog; the app
  restarts if its `HTTP_PORT` differs), the local API port, **Start the services
  automatically** (a scheduled task for your account; see
  [DESKTOP_INSTALLATION.md §4](DESKTOP_INSTALLATION.md#4-first-start)), **Start services**.
- **Synchronization:** same controls as the Synchronization page.
- **Background worker:** start / stop the worker container (asks for confirmation). A
  running synchronization is recorded as interrupted and retried later.
- **Databases and storage**, **About and diagnostics:** versions, sizes, retention, the
  object store, and the app's own self-check.

## 7. When something is wrong

| You see | Meaning | Do |
|---|---|---|
| "Docker is not running" | Docker Desktop is closed | Start Docker Desktop, then **Start services** |
| "Stack not started" / container stopped | Services are down | **Start services** |
| "Stack folder not configured" | First start, or the folder moved | **Choose stack folder…** |
| Run **blocked** | The approval gate refused | Read the reason on the Synchronization page; nothing was downloaded |
| Run **interrupted** | Worker or PC stopped during a run | Nothing to do; the next tick retries |
| Run queued but worker not running | The worker container is stopped | Settings → Background worker → Start worker |
| Heartbeat older than 3 minutes | Worker is stuck or overloaded | See [DESKTOP_OPERATIONS.md §3](DESKTOP_OPERATIONS.md#3-troubleshooting) |
