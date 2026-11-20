# EduIntelligence Desktop — security

Scope: the Windows desktop installation (Electron app, local Docker stack, scheduled task,
installer). Platform-wide controls (authorization, data governance, disclosure control)
are in [SECURITY.md](SECURITY.md) and [DATA_GOVERNANCE.md](DATA_GOVERNANCE.md) and apply
unchanged. Design rationale: [DESKTOP_ARCHITECTURE.md §3.5, §6](DESKTOP_ARCHITECTURE.md).

## 1. Trust boundaries

```
renderer (page)  ──allow-listed IPC──▶  Electron main  ──execFile, fixed argv──▶  docker
      │                                      │
      └──same-origin HTTP──▶ loopback server (127.0.0.1:random) ──/api/* only──▶ nginx 127.0.0.1:HTTP_PORT ──▶ API
```

- The page is untrusted relative to main: it can only call 11 allow-listed functions.
- Main never reads the stack `.env` secrets; it reads only `HTTP_PORT`.
- Authorization stays in the API. The desktop app adds no privileged path around it.

## 2. Renderer hardening

| Control | Setting |
|---|---|
| Isolation | `contextIsolation: true`, `sandbox: true`, `nodeIntegration: false`, `webSecurity: true`, no `<webview>` |
| Bridge | `window.eiDesktop`, frozen; 11 typed functions; no `ipcRenderer`, Node.js, filesystem, shell or SQL |
| IPC | Channel allow-list; every call checks the sender's origin; payloads validated strictly (wrong type or extra arguments rejected) |
| Content | Only files packaged with the app; Content-Security-Policy `default-src 'self'` on every response; no remote content |
| Navigation | `will-navigate`, redirects, `window.open` and new windows denied outside the app origin |
| Permissions | Every permission request (camera, notifications, …) denied |
| Self-check | `EduIntelligence.exe --self-test` verifies the above; run by the release validation |

Known risk: the CSP allows `'unsafe-inline'` scripts because the Next.js static export
bootstraps with inline scripts. Mitigated by having no remote content, no user-generated
HTML and the navigation lock.

## 3. Bridge functions and what they can do

| Function | Effect | Guard |
|---|---|---|
| `appInfo`, `getSettings`, `stackStatus`, `hostMetrics`, `getAutostart` | Read only | — |
| `setSettings` | Only `closeToTray`, `startMinimized` | Stack folder and API port rejected |
| `startWorker`, `stopWorker` | `docker compose start/stop worker` | Native confirmation dialog |
| `ensureStack` | `docker compose up -d --no-build --no-recreate` | Native confirmation dialog |
| `chooseStackFolder` | Sets the stack folder | Windows folder dialog only; the page cannot pass a path; folder must contain both compose files; only `HTTP_PORT` is read |
| `setAutostart(boolean)` | Creates / deletes the scheduled task | Native confirmation when enabling |

Docker is invoked with `execFile` (no shell), project name and compose files fixed. The app
can never build images, recreate containers, remove volumes or run arbitrary commands.

## 4. Network exposure

- nginx is published on `127.0.0.1:HTTP_PORT` only (desktop compose override); the base
  file's all-interfaces binding is overridden. Prometheus and Grafana (optional
  `monitoring` profile) are loopback-only as well. Nothing listens on `0.0.0.0`.
- The loopback server binds `127.0.0.1` on a random port and rejects requests whose `Host`
  header is not its own (DNS-rebinding protection, HTTP 421).
- Only `/api/*` is proxied; everything else is served from the packaged files.
- The only outbound connection the stack makes is the synchronization pull, and only after
  the approval gate passes.

## 5. Sessions and credentials

- Sign-in uses the existing account, password and MFA. The session cookie is `HttpOnly`,
  `Secure`, `SameSite=Strict` and stays in the app's own browser profile under
  `%APPDATA%\EduIntelligence`.
- No secret, token or environment value is shown in the app, written to its logs, or passed
  through IPC.
- Stack secrets live in the stack folder's `.env`. Restrict it to your account:

  ```powershell
  icacls .env /inheritance:r /grant:r "${env:USERNAME}:(R,W)"
  ```

## 6. Real learner data

Real data is blocked by default, at three independent points:

1. The scheduler ships **disabled**.
2. The approval gate refuses a non-synthetic source unless `EI_EDUEXPORT_REAL_DATA_APPROVED`
   is set, and requires an active data contract for every dataset.
3. The sync engine re-checks the same conditions itself.

Leave `EI_EDUEXPORT_*` empty and the approval unset until the legal basis, the data
agreements and explicit written approval exist ([ILMILDIZI_GO_LIVE.md](ILMILDIZI_GO_LIVE.md)).
Blocked runs are recorded with the reason; nothing is downloaded.

## 7. Windows integration

- Installer: per-user NSIS, `asInvoker`, no elevation, no machine-wide changes. Not yet
  code-signed: SmartScreen warns, and users cannot verify the publisher. Sign releases
  before distributing outside the team.
- Scheduled task: current user, interactive token, `LeastPrivilege`, runs only the installed
  `EduIntelligence.exe --ensure-stack`. Created only after the user confirms; removed on
  uninstall (kept on update). The task XML is written to a private temporary folder and
  removed after registration; `schtasks.exe` is called by its full System32 path.
- Ensure mode starts existing containers only; it cannot apply new code or migrations.
- Uninstall never removes data (Docker volumes, `.env`, backups, `%APPDATA%`).

## 8. Data at rest

Databases, model artifacts and backups live in Docker volumes on the PC's disk. Backups are
encrypted ([BACKUP_STRATEGY.md](BACKUP_STRATEGY.md#keys)); keep the backup key off this PC.
Docker volumes themselves are not encrypted by the app: use BitLocker on the drive that holds
Docker's disk image.

## 9. Reporting a problem

Treat any of these as a security incident and stop the worker until it is understood: a run
that downloaded data while the gate should have blocked it, the API reachable from another
computer, an unexpected scheduled task under `\EduIntelligence\`, or a bridge function doing
something not listed in §3.
