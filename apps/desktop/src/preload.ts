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
};

contextBridge.exposeInMainWorld("eiDesktop", Object.freeze(api));
