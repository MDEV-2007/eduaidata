/**
 * Electron main process (docs/DESKTOP_ARCHITECTURE.md §3, §3.5).
 *
 * Owns the window, tray, settings, the loopback UI server and Docker Compose control.
 * Quitting the UI never stops the backend: the worker is a container managed by Docker;
 * stopping it is a separate, confirmed action.
 */
import { existsSync } from "node:fs";
import path from "node:path";

import {
  app,
  BrowserWindow,
  dialog,
  ipcMain,
  Menu,
  nativeImage,
  session,
  Tray,
  type IpcMainInvokeEvent,
} from "electron";

import { stackStatus, workerAction } from "./docker";
import {
  assertNoPayload,
  CHANNELS,
  isAllowedNavigation,
  isTrustedSender,
  parseSettingsSet,
} from "./ipc";
import { HostMonitor } from "./metrics";
import { windowWebPreferences } from "./security";
import { startLoopbackServer, type LoopbackServer } from "./server";
import { SettingsStore } from "./settings";

const SELF_TEST = process.argv.includes("--self-test");
const TRAY_REFRESH_MS = 60_000;

let mainWindow: BrowserWindow | null = null;
let tray: Tray | null = null;
let server: LoopbackServer | null = null;
let quitting = false;
const settings = new SettingsStore(path.join(app.getPath("userData"), "settings.json"));
const monitor = new HostMonitor(app.getPath("userData"));

/** Repository root while running from source (apps/desktop/dist/src → repo). */
function devStackDir(): string | null {
  if (app.isPackaged) return null;
  const root = path.resolve(__dirname, "..", "..", "..", "..");
  return existsSync(path.join(root, "docker-compose.desktop.yml")) ? root : null;
}

function stackDir(): string | null {
  return settings.get().stackDir ?? devStackDir();
}

/** Built UI: packaged resources, else the dashboard's static export, else the foundation page. */
function uiDir(): string {
  const candidates = app.isPackaged
    ? [path.join(process.resourcesPath, "ui")]
    : [path.resolve(__dirname, "..", "..", "..", "dashboard", "out")];
  candidates.push(path.resolve(__dirname, "..", "..", "static"));
  return candidates.find((dir) => existsSync(path.join(dir, "index.html"))) ?? candidates.at(-1)!;
}

/** Workstation start page when the dashboard's desktop build is installed. */
function homePath(): string {
  return existsSync(path.join(uiDir(), "desktop", "index.html")) ? "/desktop/" : "/";
}

function openPage(pathname: string): void {
  if (!mainWindow || !server) return;
  void mainWindow.loadURL(server.origin + pathname);
  showWindow();
}

function trayIcon(): Electron.NativeImage {
  // 16x16 teal disc drawn in memory (BGRA); no image asset to ship or tamper with.
  const size = 16;
  const pixels = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const inside = (x - 7.5) ** 2 + (y - 7.5) ** 2 <= 49;
      const i = (y * size + x) * 4;
      pixels.set(inside ? [0xa6, 0xb8, 0x14, 0xff] : [0, 0, 0, 0], i);
    }
  }
  return nativeImage.createFromBitmap(pixels, { width: size, height: size });
}

function showWindow(): void {
  if (!mainWindow) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

async function confirm(message: string, detail: string): Promise<boolean> {
  const options = {
    type: "warning" as const,
    buttons: ["Cancel", "Continue"],
    defaultId: 0,
    cancelId: 0,
    noLink: true,
    title: "EduIntelligence",
    message,
    detail,
  };
  const result = mainWindow
    ? await dialog.showMessageBox(mainWindow, options)
    : await dialog.showMessageBox(options);
  return result.response === 1;
}

async function changeWorker(action: "start-worker" | "stop-worker"): Promise<{
  ok: boolean;
  cancelled?: boolean;
  error?: string;
}> {
  const stopping = action === "stop-worker";
  const proceed = await confirm(
    stopping ? "Stop the background worker?" : "Start the background worker?",
    stopping
      ? "Scheduled synchronization, imports and model training pause until it is started again. A running job is recorded as interrupted."
      : "The worker resumes scheduled jobs. Approval gates still apply.",
  );
  if (!proceed) return { ok: false, cancelled: true };
  try {
    await workerAction(stackDir(), action);
    await refreshTray();
    return { ok: true };
  } catch (error) {
    return { ok: false, error: (error as Error).message };
  }
}

async function workerLabel(): Promise<string> {
  const status = await stackStatus(stackDir());
  if (!status.available) {
    return status.error === "stack_not_configured" ? "Worker: stack not configured" : "Worker: Docker unavailable";
  }
  const worker = status.services.find((s) => s.service === "worker");
  return `Worker: ${worker ? worker.state : "not created"}`;
}

async function refreshTray(): Promise<void> {
  if (!tray) return;
  const label = await workerLabel();
  tray.setToolTip(`EduIntelligence — ${label}`);
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: "Open EduIntelligence", click: showWindow },
      ...(homePath() === "/desktop/"
        ? [{ label: "Open synchronization", click: () => openPage("/desktop/sync/") }]
        : []),
      { type: "separator" },
      { label, enabled: false },
      { label: "Start worker…", click: () => void changeWorker("start-worker") },
      { label: "Stop worker…", click: () => void changeWorker("stop-worker") },
      { type: "separator" },
      {
        label: "Quit EduIntelligence (worker keeps running)",
        click: () => {
          quitting = true;
          app.quit();
        },
      },
    ]),
  );
}

function guard(event: IpcMainInvokeEvent): void {
  const url = event.senderFrame?.url ?? "";
  if (!server || !isTrustedSender(url, server.origin)) {
    throw new Error("IPC from an untrusted frame");
  }
}

function registerIpc(): void {
  const simple = (channel: string, handler: () => unknown): void => {
    ipcMain.handle(channel, async (event, ...args: unknown[]) => {
      guard(event);
      assertNoPayload(channel, args);
      return handler();
    });
  };
  simple(CHANNELS.appInfo, () => ({
    name: app.getName(),
    version: app.getVersion(),
    electron: process.versions.electron,
    platform: process.platform,
    packaged: app.isPackaged,
    stackConfigured: stackDir() !== null,
  }));
  simple(CHANNELS.settingsGet, () => {
    const { closeToTray, startMinimized, apiPort } = settings.get();
    return { closeToTray, startMinimized, apiPort, stackConfigured: stackDir() !== null };
  });
  ipcMain.handle(CHANNELS.settingsSet, async (event, ...args: unknown[]) => {
    guard(event);
    const patch = parseSettingsSet(args);
    const next = await settings.update(patch);
    return { closeToTray: next.closeToTray, startMinimized: next.startMinimized };
  });
  simple(CHANNELS.stackStatus, () => stackStatus(stackDir()));
  simple(CHANNELS.workerStart, () => changeWorker("start-worker"));
  simple(CHANNELS.workerStop, () => changeWorker("stop-worker"));
  simple(CHANNELS.hostMetrics, () => monitor.read());
}

function hardenSessions(): void {
  const ses = session.defaultSession;
  ses.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
  ses.setPermissionCheckHandler(() => false);
  app.on("web-contents-created", (_event, contents) => {
    contents.on("will-navigate", (event, url) => {
      if (!server || !isAllowedNavigation(url, server.origin)) event.preventDefault();
    });
    contents.on("will-redirect", (event, url) => {
      if (!server || !isAllowedNavigation(url, server.origin)) event.preventDefault();
    });
    contents.on("will-attach-webview", (event) => event.preventDefault());
    contents.setWindowOpenHandler(() => ({ action: "deny" }));
  });
}

async function createWindow(): Promise<void> {
  if (!server) throw new Error("server not started");
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 680,
    show: false,
    backgroundColor: "#0b0f14",
    title: "EduIntelligence",
    autoHideMenuBar: true,
    webPreferences: windowWebPreferences(path.join(__dirname, "preload.js"), app.isPackaged),
  });
  mainWindow.on("close", (event) => {
    if (!quitting && !SELF_TEST && settings.get().closeToTray) {
      event.preventDefault();
      mainWindow?.hide();
    }
  });
  // Windows logoff/shutdown: let the app exit cleanly instead of hiding to tray.
  mainWindow.on("session-end", () => {
    quitting = true;
    app.quit();
  });
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
  if (!SELF_TEST && !settings.get().startMinimized) {
    mainWindow.once("ready-to-show", () => mainWindow?.show());
  }
  await mainWindow.loadURL(server.origin + homePath());
}

async function runSelfTest(): Promise<void> {
  const window = mainWindow;
  if (!window || !server) throw new Error("window not ready");
  const page = (await window.webContents.executeJavaScript(`(async () => ({
    require: typeof require,
    process: typeof process,
    ipcRenderer: typeof ipcRenderer,
    api: typeof window.eiDesktop === "object" ? Object.keys(window.eiDesktop).sort() : null,
    frozen: Object.isFrozen(window.eiDesktop),
    csp: (await fetch(location.href)).headers.get("content-security-policy"),
    appInfo: await window.eiDesktop.appInfo(),
    badSettings: await window.eiDesktop.setSettings({ stackDir: "C:/evil" }).then(() => "accepted", () => "rejected"),
  }))()`)) as Record<string, unknown>;
  // Electron has no web-preferences getter; check the effects instead.
  const pid = window.webContents.getOSProcessId();
  const metric = app.getAppMetrics().find((m) => m.pid === pid);
  await window.webContents.executeJavaScript(`location.href = "https://example.com/"; 1`);
  await new Promise((r) => setTimeout(r, 500));
  const report = {
    origin: server.origin,
    // exposeInMainWorld throws without context isolation, so a frozen API proves it.
    contextIsolation: page["frozen"] === true,
    nodeIntegration: page["require"] !== "undefined" || page["process"] !== "undefined",
    sandbox: metric?.sandboxed ?? null,
    // The app may move between its own pages (e.g. to /login/); it must never leave its origin.
    navigationBlocked: new URL(window.webContents.getURL()).origin === server.origin,
    ...page,
  };
  const ok =
    report.contextIsolation === true &&
    report.nodeIntegration === false &&
    report.sandbox === true &&
    report.navigationBlocked &&
    page["require"] === "undefined" &&
    page["process"] === "undefined" &&
    page["ipcRenderer"] === "undefined" &&
    page["frozen"] === true &&
    page["badSettings"] === "rejected" &&
    typeof page["csp"] === "string" &&
    (page["csp"] as string).includes("default-src 'self'");
  process.stdout.write(`SELF-TEST ${ok ? "PASS" : "FAIL"} ${JSON.stringify(report)}\n`);
  app.exit(ok ? 0 : 1);
}

async function start(): Promise<void> {
  await settings.load();
  hardenSessions();
  registerIpc();
  server = await startLoopbackServer({
    uiDir: uiDir(),
    apiOrigin: `http://127.0.0.1:${settings.get().apiPort}`,
  });
  await createWindow();
  if (SELF_TEST) {
    await runSelfTest();
    return;
  }
  tray = new Tray(trayIcon());
  tray.on("click", showWindow);
  await refreshTray();
  setInterval(() => void refreshTray(), TRAY_REFRESH_MS).unref();
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", showWindow);
  app.on("before-quit", () => {
    quitting = true;
  });
  // The tray keeps the app alive with no window; only an explicit quit ends it.
  app.on("window-all-closed", () => {
    if (SELF_TEST) app.quit();
  });
  app.on("will-quit", () => {
    void server?.close();
  });
  app
    .whenReady()
    .then(start)
    .catch((error: unknown) => {
      dialog.showErrorBox("EduIntelligence failed to start", (error as Error).message);
      app.exit(1);
    });
}
