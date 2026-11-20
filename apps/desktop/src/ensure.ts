/**
 * `--ensure-stack`: make sure the local EduIntelligence services are running
 * (docs/DESKTOP_ARCHITECTURE.md §15). Run by the Windows scheduled task at sign-in and
 * from the app's "Start services" action.
 *
 * Never builds images and never recreates containers (`up -d --no-build --no-recreate`),
 * so it cannot introduce new code or database migrations; it only starts what the operator
 * already built. Data volumes are never touched.
 */
import http from "node:http";

import { composeBase, runDocker, validStackDir, type DockerRunner } from "./docker";

export const EXIT = {
  ok: 0,
  notConfigured: 2,
  dockerUnavailable: 3,
  composeFailed: 4,
  apiUnavailable: 5,
} as const;

export interface EnsureOptions {
  stackDir: string | null;
  apiPort: number;
  log: (line: string) => void;
  docker?: DockerRunner;
  /** Probe the API through nginx; true once FastAPI answers (any status below 500). */
  apiReady?: (port: number) => Promise<boolean>;
  sleep?: (ms: number) => Promise<void>;
  /** Docker Desktop can take minutes to start after sign-in. */
  dockerWaitMs?: number;
  apiWaitMs?: number;
  pollMs?: number;
}

export function upArgs(stackDir: string): string[] {
  return [...composeBase(stackDir), "up", "-d", "--no-build", "--no-recreate"];
}

/** GET /api/v1/auth/me without credentials: 401 from FastAPI proves the API is serving. */
export function probeApi(port: number): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(
      { host: "127.0.0.1", port, path: "/api/v1/auth/me", timeout: 5_000 },
      (res) => {
        res.resume();
        resolve((res.statusCode ?? 599) < 500);
      },
    );
    req.on("timeout", () => req.destroy());
    req.on("error", () => resolve(false));
  });
}

async function waitFor(
  check: () => Promise<boolean>,
  totalMs: number,
  pollMs: number,
  sleep: (ms: number) => Promise<void>,
): Promise<boolean> {
  const deadline = Date.now() + totalMs;
  for (;;) {
    if (await check()) return true;
    if (Date.now() + pollMs > deadline) return false;
    await sleep(pollMs);
  }
}

export async function ensureStack(options: EnsureOptions): Promise<number> {
  const docker = options.docker ?? runDocker;
  const sleep = options.sleep ?? ((ms: number) => new Promise((r) => setTimeout(r, ms)));
  const poll = options.pollMs ?? 10_000;
  const { log, stackDir } = options;

  if (stackDir === null || !(await validStackDir(stackDir))) {
    log("stack folder not configured; choose it in Settings");
    return EXIT.notConfigured;
  }

  const dockerUp = await waitFor(
    async () => {
      try {
        await docker(["info", "--format", "{{.ServerVersion}}"], stackDir, 20_000);
        return true;
      } catch {
        return false;
      }
    },
    options.dockerWaitMs ?? 5 * 60_000,
    poll,
    sleep,
  );
  if (!dockerUp) {
    log("Docker is not running; enable 'Start Docker Desktop when you sign in'");
    return EXIT.dockerUnavailable;
  }

  try {
    await docker(upArgs(stackDir), stackDir, 10 * 60_000);
    log("compose up: containers started (no build, no recreate)");
  } catch (error) {
    log(`compose up failed: ${(error as Error).message}`);
    return EXIT.composeFailed;
  }

  const ready = options.apiReady ?? probeApi;
  if (!(await waitFor(() => ready(options.apiPort), options.apiWaitMs ?? 3 * 60_000, poll, sleep))) {
    log(`API did not answer on 127.0.0.1:${options.apiPort}`);
    return EXIT.apiUnavailable;
  }
  log("API is answering");
  return EXIT.ok;
}
