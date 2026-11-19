/**
 * Docker Compose control with fixed arguments only (docs/DESKTOP_ARCHITECTURE.md §3.5).
 *
 * No shell is used and no argument comes from the renderer: the project name, compose files
 * and verbs are constants; the stack directory comes from main-process settings and must
 * contain both compose files.
 */
import { execFile } from "node:child_process";
import { access } from "node:fs/promises";
import path from "node:path";

export const PROJECT = "eduintel";
export const COMPOSE_FILES = ["docker-compose.yml", "docker-compose.desktop.yml"] as const;
const TIMEOUT_MS = 30_000;
const MAX_OUTPUT = 1024 * 1024;

export type StackAction = "ps" | "start-worker" | "stop-worker";

export interface ServiceStatus {
  service: string;
  state: string;
  health: string | null;
}

export interface StackStatus {
  available: boolean;
  services: ServiceStatus[];
  error: string | null;
}

export function composeArgs(stackDir: string, action: StackAction): string[] {
  const base = ["compose", "-p", PROJECT];
  for (const file of COMPOSE_FILES) base.push("-f", path.join(stackDir, file));
  switch (action) {
    case "ps":
      return [...base, "ps", "--all", "--format", "json"];
    case "start-worker":
      return [...base, "start", "worker"];
    case "stop-worker":
      return [...base, "stop", "worker"];
  }
}

export async function validStackDir(stackDir: string | null): Promise<boolean> {
  if (stackDir === null || !path.isAbsolute(stackDir)) return false;
  try {
    await Promise.all(COMPOSE_FILES.map((f) => access(path.join(stackDir, f))));
    return true;
  } catch {
    return false;
  }
}

/** Parse `docker compose ps --format json`: one JSON object per line, or a JSON array. */
export function parsePs(output: string): ServiceStatus[] {
  const trimmed = output.trim();
  if (trimmed === "") return [];
  const rows: unknown[] = trimmed.startsWith("[")
    ? (JSON.parse(trimmed) as unknown[])
    : trimmed.split(/\r?\n/).filter(Boolean).map((line) => JSON.parse(line) as unknown);
  return rows
    .filter((r): r is Record<string, unknown> => typeof r === "object" && r !== null)
    .map((r) => ({
      service: String(r["Service"] ?? ""),
      state: String(r["State"] ?? "unknown"),
      health: typeof r["Health"] === "string" && r["Health"] !== "" ? r["Health"] : null,
    }))
    .filter((s) => s.service !== "")
    .sort((a, b) => a.service.localeCompare(b.service));
}

function run(stackDir: string, action: StackAction): Promise<string> {
  return new Promise((resolve, reject) => {
    execFile(
      "docker",
      composeArgs(stackDir, action),
      { cwd: stackDir, timeout: TIMEOUT_MS, maxBuffer: MAX_OUTPUT, windowsHide: true, shell: false },
      (error, stdout, stderr) => {
        if (error) {
          // First stderr line only: enough to diagnose, no environment dump.
          const line = String(stderr).split(/\r?\n/).find(Boolean) ?? error.message;
          reject(new Error(line.slice(0, 300)));
          return;
        }
        resolve(String(stdout));
      },
    );
  });
}

export async function stackStatus(stackDir: string | null): Promise<StackStatus> {
  if (!(await validStackDir(stackDir)) || stackDir === null) {
    return { available: false, services: [], error: "stack_not_configured" };
  }
  try {
    return { available: true, services: parsePs(await run(stackDir, "ps")), error: null };
  } catch (error) {
    return { available: false, services: [], error: (error as Error).message };
  }
}

export async function workerAction(
  stackDir: string | null,
  action: "start-worker" | "stop-worker",
): Promise<void> {
  if (!(await validStackDir(stackDir)) || stackDir === null) {
    throw new Error("stack_not_configured");
  }
  await run(stackDir, action);
}
