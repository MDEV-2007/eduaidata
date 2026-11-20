import assert from "node:assert/strict";
import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import { composeArgs, parsePs, PROJECT, validStackDir } from "../src/docker";
import {
  ALLOWED_CHANNELS,
  assertNoPayload,
  CHANNELS,
  isAllowedNavigation,
  isTrustedSender,
  parseSettingsSet,
} from "../src/ipc";
import { cpuUsageBetween } from "../src/metrics";
import { windowWebPreferences } from "../src/security";
import { DEFAULT_SETTINGS, normalizeSettings, SettingsStore } from "../src/settings";

const SRC = path.resolve(__dirname, "..", "..", "src");

describe("IPC contract", () => {
  it("preload uses exactly the allow-listed channels", async () => {
    const preload = await readFile(path.join(SRC, "preload.ts"), "utf8");
    const used = new Set([...preload.matchAll(/ipcRenderer\.invoke\("([^"]+)"/g)].map((m) => m[1]));
    assert.deepEqual([...used].sort(), [...ALLOWED_CHANNELS].sort());
    assert.doesNotMatch(preload, /exposeInMainWorld\([^)]*ipcRenderer\s*\)/);
    assert.doesNotMatch(preload, /ipcRenderer\.(send|on)\b/);
    assert.doesNotMatch(preload, /require\(|child_process|node:fs/);
  });

  it("rejects payloads on argument-less channels", () => {
    assertNoPayload(CHANNELS.stackStatus, []);
    assertNoPayload(CHANNELS.stackStatus, [undefined]);
    assert.throws(() => assertNoPayload(CHANNELS.workerStop, ["now"]));
    assert.throws(() => assertNoPayload("shell:exec", []));
  });

  it("validates settings patches strictly", () => {
    assert.deepEqual(parseSettingsSet([{ closeToTray: false }]), { closeToTray: false });
    for (const bad of [[], [null], [[]], [{ stackDir: "C:/x" }], [{ apiPort: 1 }], [{ closeToTray: "no" }], [{}, {}]]) {
      assert.throws(() => parseSettingsSet(bad), TypeError, JSON.stringify(bad));
    }
  });

  it("trusts only the exact app origin", () => {
    const origin = "http://127.0.0.1:51234";
    assert.ok(isTrustedSender(`${origin}/ml?id=1`, origin));
    for (const bad of [
      "http://127.0.0.1:51235/",
      "http://127.0.0.1:51234.evil.com/",
      "https://127.0.0.1:51234/",
      "file:///C:/x.html",
      "not a url",
      "",
    ]) {
      assert.equal(isTrustedSender(bad, origin), false, bad);
      assert.equal(isAllowedNavigation(bad, origin), false, bad);
    }
  });
});

describe("window hardening", () => {
  it("isolates the renderer", () => {
    const prefs = windowWebPreferences("C:/app/preload.js", true);
    assert.equal(prefs.contextIsolation, true);
    assert.equal(prefs.nodeIntegration, false);
    assert.equal(prefs.nodeIntegrationInWorker, false);
    assert.equal(prefs.nodeIntegrationInSubFrames, false);
    assert.equal(prefs.sandbox, true);
    assert.equal(prefs.webSecurity, true);
    assert.equal(prefs.webviewTag, false);
    assert.equal(prefs.allowRunningInsecureContent, false);
    assert.equal(prefs.devTools, false);
  });
});

describe("docker control", () => {
  it("builds fixed argument lists with no shell input", () => {
    const args = composeArgs("C:\\EduIntelligence", "stop-worker");
    assert.deepEqual(args.slice(0, 3), ["compose", "-p", PROJECT]);
    assert.deepEqual(args.slice(-2), ["stop", "worker"]);
    assert.ok(args.includes(path.join("C:\\EduIntelligence", "docker-compose.desktop.yml")));
    assert.deepEqual(composeArgs("C:\\s", "ps").slice(-4), ["ps", "--all", "--format", "json"]);
  });

  it("parses both compose ps output formats", () => {
    const lines = '{"Service":"worker","State":"running","Health":""}\n{"Service":"api","State":"running","Health":"healthy"}\n';
    assert.deepEqual(parsePs(lines), [
      { service: "api", state: "running", health: "healthy" },
      { service: "worker", state: "running", health: null },
    ]);
    assert.deepEqual(parsePs('[{"Service":"redis","State":"exited"}]'), [
      { service: "redis", state: "exited", health: null },
    ]);
    assert.deepEqual(parsePs(""), []);
  });

  it("requires both compose files in an absolute stack folder", async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), "ei-stack-"));
    assert.equal(await validStackDir(null), false);
    assert.equal(await validStackDir("relative/dir"), false);
    await writeFile(path.join(dir, "docker-compose.yml"), "services: {}\n");
    assert.equal(await validStackDir(dir), false);
    await writeFile(path.join(dir, "docker-compose.desktop.yml"), "services: {}\n");
    assert.equal(await validStackDir(dir), true);
  });
});

describe("settings", () => {
  it("normalizes malformed values to defaults", () => {
    assert.deepEqual(normalizeSettings(null), DEFAULT_SETTINGS);
    assert.deepEqual(
      normalizeSettings({ closeToTray: "yes", apiPort: 80, stackDir: "rel", extra: 1 }),
      DEFAULT_SETTINGS,
    );
  });

  it("persists atomically and survives a corrupt file", async () => {
    const file = path.join(await mkdtemp(path.join(os.tmpdir(), "ei-settings-")), "settings.json");
    const store = new SettingsStore(file);
    assert.deepEqual(await store.load(), DEFAULT_SETTINGS);
    await store.update({ closeToTray: false });
    assert.equal((await new SettingsStore(file).load()).closeToTray, false);
    await writeFile(file, "{not json");
    assert.deepEqual(await new SettingsStore(file).load(), DEFAULT_SETTINGS);
  });
});

describe("host metrics", () => {
  it("computes CPU usage from deltas only", () => {
    assert.equal(cpuUsageBetween({ idle: 100, total: 200 }, { idle: 150, total: 300 }), 0.5);
    assert.equal(cpuUsageBetween({ idle: 1, total: 1 }, { idle: 1, total: 1 }), null);
  });
});
