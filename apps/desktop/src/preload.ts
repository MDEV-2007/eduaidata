/**
 * Preload (sandboxed): exposes a minimal, typed API as ``window.eiDesktop``.
 *
 * No ipcRenderer, Node.js API, filesystem, shell or SQL access reaches the page. Each
 * function maps to one allow-listed channel; channel names mirror src/ipc.ts (a sandboxed
 * preload cannot import local modules) and test/ipc.test.ts checks they match.
 */
import { contextBridge, ipcRenderer } from "electron";

const api = {
  appInfo: () => ipcRenderer.invoke("app:info"),
  getSettings: () => ipcRenderer.invoke("settings:get"),
  setSettings: (patch: { closeToTray?: boolean; startMinimized?: boolean }) =>
    ipcRenderer.invoke("settings:set", patch),
  stackStatus: () => ipcRenderer.invoke("stack:status"),
  /** Main shows a native confirmation dialog; the page cannot skip it. */
  startWorker: () => ipcRenderer.invoke("worker:start"),
  stopWorker: () => ipcRenderer.invoke("worker:stop"),
  hostMetrics: () => ipcRenderer.invoke("host:metrics"),
  /** Start the Docker services (no build, no recreate); main asks for confirmation. */
  ensureStack: () => ipcRenderer.invoke("stack:ensure"),
  /** Main opens a native folder dialog; the page never supplies a path. */
  chooseStackFolder: () => ipcRenderer.invoke("stack:choose"),
  getAutostart: () => ipcRenderer.invoke("autostart:get"),
  setAutostart: (enabled: boolean) => ipcRenderer.invoke("autostart:set", enabled),
};

contextBridge.exposeInMainWorld("eiDesktop", Object.freeze(api));
