/**
 * The complete IPC contract between renderer and main (docs/DESKTOP_ARCHITECTURE.md §3.5).
 *
 * Every channel is listed here; main registers handlers only for these names and checks
 * that each call comes from the app's own page. Payloads are validated before use.
 * The preload script mirrors CHANNELS (it cannot import this file in a sandbox);
 * test/ipc.test.ts keeps the two in step.
 */
import { parseRendererPatch, type RendererSettingsPatch } from "./settings";

export const CHANNELS = {
  appInfo: "app:info",
  settingsGet: "settings:get",
  settingsSet: "settings:set",
  stackStatus: "stack:status",
  workerStart: "worker:start",
  workerStop: "worker:stop",
  hostMetrics: "host:metrics",
  stackEnsure: "stack:ensure",
  stackChoose: "stack:choose",
  autostartGet: "autostart:get",
  autostartSet: "autostart:set",
} as const;

export type Channel = (typeof CHANNELS)[keyof typeof CHANNELS];

export const ALLOWED_CHANNELS: ReadonlySet<string> = new Set(Object.values(CHANNELS));

/** Channels whose payload must be empty. */
const NO_PAYLOAD: ReadonlySet<string> = new Set([
  CHANNELS.appInfo,
  CHANNELS.settingsGet,
  CHANNELS.stackStatus,
  CHANNELS.workerStart,
  CHANNELS.workerStop,
  CHANNELS.hostMetrics,
  CHANNELS.stackEnsure,
  CHANNELS.stackChoose,
  CHANNELS.autostartGet,
]);

export function assertNoPayload(channel: string, args: readonly unknown[]): void {
  if (!NO_PAYLOAD.has(channel)) throw new Error(`unexpected channel ${channel}`);
  if (args.length > 0 && !(args.length === 1 && args[0] === undefined)) {
    throw new TypeError(`${channel} takes no arguments`);
  }
}

export function parseSettingsSet(args: readonly unknown[]): RendererSettingsPatch {
  if (args.length !== 1) throw new TypeError("settings:set takes exactly one argument");
  return parseRendererPatch(args[0]);
}

export function parseAutostartSet(args: readonly unknown[]): boolean {
  if (args.length !== 1 || typeof args[0] !== "boolean") {
    throw new TypeError("autostart:set takes exactly one boolean");
  }
  return args[0];
}

/** True only for the app's own loopback origin (exact match, no prefix tricks). */
export function isTrustedSender(senderUrl: string, appOrigin: string): boolean {
  try {
    return new URL(senderUrl).origin === appOrigin;
  } catch {
    return false;
  }
}

/** Navigation is allowed only within the app origin. */
export function isAllowedNavigation(targetUrl: string, appOrigin: string): boolean {
  return isTrustedSender(targetUrl, appOrigin);
}
