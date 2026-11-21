"use client";

/**
 * Connection handling for the desktop workstation (docs/DESKTOP_ARCHITECTURE.md §14):
 * tell "the API could not be reached" apart from "the API answered with an error",
 * explain the likely cause from the Docker stack state, and retry with a backoff.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "@/lib/api";
import type { StackStatus } from "@/lib/desktop";
import { tr } from "@/lib/i18n";

/** True when the request never reached a working API (as opposed to a 4xx/500 answer). */
export function isConnectivityError(error: unknown): boolean {
  if (error instanceof ApiError) return error.status === 502 || error.status === 503 || error.status === 504;
  return error instanceof TypeError; // fetch() itself failed
}

/** Retry quickly right after an outage starts, then back off. */
export function reconnectDelay(outageMs: number): number {
  if (outageMs < 30_000) return 2_000;
  if (outageMs < 120_000) return 5_000;
  return 15_000;
}

export interface Diagnosis {
  title: string;
  detail: string;
}

const STACK_HINT =
  tr("Start it in the stack folder: docker compose -f docker-compose.yml -f docker-compose.desktop.yml up -d");

/**
 * Most likely reason the API is unreachable, from the Electron view of the Docker stack.
 * Without the bridge (plain browser) only the generic answer is possible.
 */
export function diagnose(stack: StackStatus | undefined): Diagnosis {
  if (stack && !stack.available) {
    if (stack.error === "stack_not_configured") {
      return {
        title: tr("The stack folder is not configured"),
        detail: tr("The desktop app does not know where the EduIntelligence Docker stack is installed."),
      };
    }
    return {
      title: tr("Docker is not running"),
      detail: tr("Docker Desktop is not running or not reachable. Start Docker Desktop; the app reconnects by itself."),
    };
  }
  if (stack?.available) {
    const service = (name: string) => stack.services.find((s) => s.service === name);
    if (stack.services.length === 0) {
      return { title: tr("The EduIntelligence stack is not started"), detail: STACK_HINT };
    }
    for (const name of ["postgres", "api", "nginx"]) {
      const s = service(name);
      if (!s) return { title: `The ${name} container does not exist`, detail: STACK_HINT };
      if (s.state !== "running") {
        return { title: `The ${name} container is ${s.state}`, detail: STACK_HINT };
      }
      if (s.health === "starting") {
        return { title: `The ${name} container is starting`, detail: tr("This usually takes under a minute.") };
      }
      if (s.health === "unhealthy") {
        return {
          title: `The ${name} container is unhealthy`,
          detail: `Check its log: docker compose logs ${name}.`,
        };
      }
    }
  }
  return {
    title: tr("The local EduIntelligence API is not reachable"),
    detail: tr("Check that Docker Desktop and the EduIntelligence stack are running."),
  };
}

export interface Reconnect {
  attempt: number;
  nextAt: number | null;
  since: number | null;
  retryNow: () => void;
}

/**
 * While ``down``, call ``retry`` with a backoff (reconnectDelay) until it is no longer down.
 * The caller decides what "down" means; retry only re-runs the check.
 */
export function useReconnect(down: boolean, retry: () => Promise<unknown> | void): Reconnect {
  const retryRef = useRef(retry);
  useEffect(() => {
    retryRef.current = retry;
  });
  const [state, setState] = useState<{ attempt: number; nextAt: number | null; since: number | null }>({
    attempt: 0,
    nextAt: null,
    since: null,
  });

  useEffect(() => {
    if (!down) return;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const since = Date.now();
    let attempt = 0;
    const schedule = () => {
      if (cancelled) return;
      const delay = reconnectDelay(Date.now() - since);
      setState({ attempt, nextAt: Date.now() + delay, since });
      timer = setTimeout(async () => {
        attempt += 1;
        try {
          await retryRef.current();
        } finally {
          schedule();
        }
      }, delay);
    };
    timer = setTimeout(schedule, 0);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [down]);

  const retryNow = useCallback(() => {
    void retryRef.current();
  }, []);
  return { ...state, retryNow };
}

/** Re-render every second (for countdowns). */
export function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setNow(Date.now()), 1_000);
    return () => clearInterval(id);
  }, [active]);
  return now;
}
