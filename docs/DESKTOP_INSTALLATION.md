# EduIntelligence Desktop — installation (Windows)

The desktop app is a window onto the local EduIntelligence services. The services
(PostgreSQL, ClickHouse, Redis, object store, API, worker, backup, nginx) run in Docker on
the same PC; see [DESKTOP_ARCHITECTURE.md](DESKTOP_ARCHITECTURE.md) for why.
Using the app: [DESKTOP_USER_GUIDE.md](DESKTOP_USER_GUIDE.md). Maintenance:
[DESKTOP_OPERATIONS.md](DESKTOP_OPERATIONS.md). Security: [DESKTOP_SECURITY.md](DESKTOP_SECURITY.md).

## 1. Requirements

- Windows 10 22H2 or Windows 11, x64, 16 GB RAM recommended, 40 GB free disk.
- Docker Desktop with the WSL 2 backend. In Docker Desktop settings enable
  **Start Docker Desktop when you sign in**; the app cannot start Docker itself.
- Git, to get the stack folder.

## 2. The stack folder (once)

```powershell
git clone https://github.com/MDEV-2007/eduaidata.git C:\EduIntelligence\stack
cd C:\EduIntelligence\stack
copy .env.example .env
```

Edit `.env`: set strong values for every password and secret, and leave the
`EI_EDUEXPORT_*` settings empty. Real learner data stays blocked until the legal basis,
agreements and explicit approval exist (`EI_EDUEXPORT_REAL_DATA_APPROVED` stays unset).

Build and start the stack once. This is the only step that builds images or applies
database migrations; the app and its scheduled task never do:

```powershell
docker compose -f docker-compose.yml -f docker-compose.desktop.yml up -d --build
docker compose exec api eduintel create-superadmin --email <admin email> --name "<name>"
```

The API is published on `127.0.0.1:HTTP_PORT` only (default 8080).

## 3. Install the app

Run `EduIntelligence-Setup-<version>.exe`. It installs for the current user only, with no
administrator rights, into `%LOCALAPPDATA%\Programs\EduIntelligence` (changeable).
The installer is not code-signed yet, so Windows SmartScreen shows "Windows protected your
PC". Choose **More info → Run anyway** only for an installer you built or received from
the maintainer.

## 4. First start

1. **Settings → Background services → Choose stack folder…** and select the stack folder
   (it must contain `docker-compose.yml` and `docker-compose.desktop.yml`). The app reads
   `HTTP_PORT` from its `.env` and nothing else; it restarts if the port changed.
2. Sign in with the super admin created above.
3. Optional: switch on **Start the services automatically**. This creates the scheduled
   task `\EduIntelligence\EnsureStack` for your account (no elevation). After sign-in and
   every 6 hours it runs `EduIntelligence.exe --ensure-stack`, which waits up to
   5 minutes for Docker, runs `docker compose up -d --no-build --no-recreate` and waits for
   the API. Its log is `%APPDATA%\EduIntelligence\logs\ensure-stack.log`.
4. The synchronization scheduler is off until a super admin enables it on the
   Synchronization page.

## 5. Update

Install the new `EduIntelligence-Setup-<version>.exe` over the old one. Settings, logs,
the scheduled task and all Docker data are kept. To update the services, pull the stack
folder and rebuild it yourself (take a backup first: `docker compose exec backup eduintel backup run --kind manual`).

## 6. Uninstall

**Settings → Apps → EduIntelligence → Uninstall.** This removes the program and the
scheduled task. It keeps:

- the stack folder and all Docker volumes (databases, models, backups);
- `%APPDATA%\EduIntelligence` (settings and logs).

Remove those yourself only after you have a backup you no longer need.

## 7. Building the installer

```powershell
npm --prefix apps/dashboard ci
npm --prefix apps/dashboard run build:desktop
cd apps/desktop
npm ci
npm run dist        # release\EduIntelligence-Setup-<version>.exe
```

`npm run pack` produces the unpacked app in `release\win-unpacked` for a quick check;
`release\win-unpacked\EduIntelligence.exe --self-test` verifies the window security settings.
