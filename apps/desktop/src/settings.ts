/**
 * Desktop settings stored as JSON in the user's app-data directory.
 *
 * Only ``closeToTray`` and ``startMinimized`` can be changed from the renderer. The stack
 * directory and API port decide which compose files are executed and where API calls go,
 * so they are set only by the main process (installer configuration or a native dialog).
 */
import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";

export interface DesktopSettings {
  closeToTray: boolean;
  startMinimized: boolean;
  /** Folder with docker-compose.yml and docker-compose.desktop.yml; null = not configured. */
  stackDir: string | null;
  /** nginx port of the local stack (HTTP_PORT), bound to 127.0.0.1. */
  apiPort: number;
}

export type RendererSettingsPatch = Partial<Pick<DesktopSettings, "closeToTray" | "startMinimized">>;

export const DEFAULT_SETTINGS: Readonly<DesktopSettings> = {
  closeToTray: true,
  startMinimized: false,
  stackDir: null,
  apiPort: 8080,
};

function isPort(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1024 && value <= 65535;
}

/** Accept a stored or default-merged object; drop anything malformed. */
export function normalizeSettings(raw: unknown): DesktopSettings {
  const source = typeof raw === "object" && raw !== null ? (raw as Record<string, unknown>) : {};
  return {
    closeToTray:
      typeof source["closeToTray"] === "boolean" ? source["closeToTray"] : DEFAULT_SETTINGS.closeToTray,
    startMinimized:
      typeof source["startMinimized"] === "boolean"
        ? source["startMinimized"]
        : DEFAULT_SETTINGS.startMinimized,
    stackDir:
      typeof source["stackDir"] === "string" && path.isAbsolute(source["stackDir"])
        ? source["stackDir"]
        : null,
    apiPort: isPort(source["apiPort"]) ? source["apiPort"] : DEFAULT_SETTINGS.apiPort,
  };
}

/** Validate a renderer patch strictly: unknown keys or wrong types are rejected. */
export function parseRendererPatch(payload: unknown): RendererSettingsPatch {
  if (typeof payload !== "object" || payload === null || Array.isArray(payload)) {
    throw new TypeError("settings patch must be an object");
  }
  const patch: RendererSettingsPatch = {};
  for (const [key, value] of Object.entries(payload)) {
    if (key !== "closeToTray" && key !== "startMinimized") {
      throw new TypeError(`setting not writable from the UI: ${key}`);
    }
    if (typeof value !== "boolean") throw new TypeError(`${key} must be a boolean`);
    patch[key] = value;
  }
  return patch;
}

export class SettingsStore {
  private current: DesktopSettings = { ...DEFAULT_SETTINGS };

  constructor(private readonly file: string) {}

  async load(): Promise<DesktopSettings> {
    try {
      this.current = normalizeSettings(JSON.parse(await readFile(this.file, "utf8")));
    } catch {
      this.current = { ...DEFAULT_SETTINGS };
    }
    return this.get();
  }

  get(): DesktopSettings {
    return { ...this.current };
  }

  async update(patch: Partial<DesktopSettings>): Promise<DesktopSettings> {
    this.current = normalizeSettings({ ...this.current, ...patch });
    await mkdir(path.dirname(this.file), { recursive: true });
    const tmp = `${this.file}.tmp`;
    await writeFile(tmp, JSON.stringify(this.current, null, 2), "utf8");
    await rename(tmp, this.file); // atomic replace: never a half-written settings file
    return this.get();
  }
}
