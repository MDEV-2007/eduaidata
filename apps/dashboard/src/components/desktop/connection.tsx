"use client";

/**
 * Connection state of the workstation (Phase 5): a full screen when the API cannot be
 * reached before sign-in data exists, a banner when it drops later, automatic reconnection
 * with backoff, and a refresh of every query once it is back.
 */
import { useQueryClient } from "@tanstack/react-query";
import { PlugZap, RefreshCw } from "lucide-react";
import { useEffect, useRef } from "react";
import { DButton, Notice } from "@/components/desktop/kit";
import { ServicesActions } from "@/components/desktop/services";
import { ApiError } from "@/lib/api";
import { diagnose, isConnectivityError, useNow, useReconnect } from "@/lib/connection";
import { bridge, localTime, useDesktopStatus, useStack } from "@/lib/desktop";
import { ME_KEY } from "@/lib/session";
import { tr } from "@/lib/i18n";

function Countdown({ nextAt, attempt }: { nextAt: number | null; attempt: number }) {
  const now = useNow(nextAt !== null);
  const seconds = nextAt === null ? null : Math.max(0, Math.ceil((nextAt - now) / 1000));
  return (
    <span className="text-xs text-zinc-500">
      {attempt > 0 ? `Attempt ${attempt} failed. ` : ""}
      {seconds === null ? "" : seconds === 0 ? tr("Retrying…") : `Next attempt in ${seconds}s.`}
    </span>
  );
}

/** Shown instead of the workstation when the API is unreachable and nothing is loaded yet. */
export function ConnectionScreen({ error, retry }: { error: unknown; retry: () => Promise<unknown> }) {
  const stack = useStack();
  const reconnect = useReconnect(true, async () => {
    await Promise.all([retry(), bridge() ? stack.refetch() : null]);
  });
  // error is null while a retry is in flight; that is still the unreachable case.
  const diagnosis = error == null || isConnectivityError(error)
    ? diagnose(stack.data)
    : {
        title: tr("The local API answered with an error"),
        detail: error instanceof Error ? error.message: tr("Unknown error."),
      };
  return (
    <div className="flex h-screen items-center justify-center p-8">
      <div className="w-full max-w-lg space-y-4 rounded-lg border border-white/10 bg-zinc-900/60 p-6">
        <div className="flex items-center gap-3">
          <PlugZap className="size-5 text-amber-400" />
          <h1 className="text-base font-semibold text-zinc-100">{diagnosis.title}</h1>
        </div>
        <p className="text-sm text-zinc-400">{diagnosis.detail}</p>
        <div className="flex items-center justify-between gap-3">
          <Countdown nextAt={reconnect.nextAt} attempt={reconnect.attempt} />
          <DButton onClick={reconnect.retryNow}>
            <RefreshCw className="size-3.5" /> {tr("Retry now")}
          </DButton>
        </div>
        {bridge() ? (
          <div className="border-t border-white/[0.06] pt-4">
            <ServicesActions onDone={reconnect.retryNow} />
          </div>
        ) : null}
      </div>
    </div>
  );
}

const SERVICE_DOWN: Record<string, string> = {
  postgres: tr("PostgreSQL is not reachable. Nothing can be read or recorded until it is back."),
  clickhouse: tr("ClickHouse is not reachable. Imports and analytics wait until it is back."),
  redis: tr("Redis is not reachable. The worker cannot receive jobs; manual runs stay queued."),
};

/** Banner above every workstation page: lost connection, API errors, unhealthy services. */
export function ConnectionBanner() {
  const queryClient = useQueryClient();
  const status = useDesktopStatus();
  const stack = useStack();
  const down = status.isError && isConnectivityError(status.error);
  const reconnect = useReconnect(down, async () => {
    await Promise.all([status.refetch(), bridge() ? stack.refetch() : null]);
  });

  // When the API comes back, refresh everything that may have failed meanwhile.
  const wasDown = useRef(false);
  useEffect(() => {
    if (down) {
      wasDown.current = true;
    } else if (wasDown.current && status.isSuccess) {
      wasDown.current = false;
      void queryClient.invalidateQueries();
    }
  }, [down, status.isSuccess, queryClient]);

  // Session ended (e.g. the API restarted with a new secret): re-check who is signed in;
  // the shell sends the user to the sign-in page when that fails too.
  const signedOut = status.error instanceof ApiError && status.error.status === 401;
  useEffect(() => {
    if (signedOut) void queryClient.invalidateQueries({ queryKey: ME_KEY });
  }, [signedOut, queryClient]);

  if (down) {
    const diagnosis = diagnose(stack.data);
    return (
      <div className="mb-4">
        <Notice tone="bad">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="font-medium">Connection lost. {diagnosis.title}.</span>
            <span className="text-rose-200/80">{diagnosis.detail}</span>
          </div>
          <div className="mt-1.5 flex items-center justify-between gap-3">
            <span className="text-xs text-rose-200/70">
              {status.dataUpdatedAt
                ? `Values below are from ${localTime(new Date(status.dataUpdatedAt).toISOString())} and may be out of date. `
                : ""}
              <Countdown nextAt={reconnect.nextAt} attempt={reconnect.attempt} />
            </span>
            <DButton onClick={reconnect.retryNow}>
              <RefreshCw className="size-3.5" /> {tr("Retry now")}
            </DButton>
          </div>
        </Notice>
      </div>
    );
  }
  if (status.isError) {
    return (
      <div className="mb-4">
        <Notice tone="bad">
          The local API answered with an error: {status.error instanceof Error ? status.error.message: tr("unknown error")}.
        </Notice>
      </div>
    );
  }
  const unhealthy = status.data
    ? (Object.keys(SERVICE_DOWN) as (keyof typeof status.data.services)[]).filter(
        (k) => !status.data.services[k].healthy,
      )
    : [];
  if (unhealthy.length === 0) return null;
  return (
    <div className="mb-4 space-y-2">
      {unhealthy.map((k) => (
        <Notice key={k} tone="warn">
          {SERVICE_DOWN[k]}
        </Notice>
      ))}
    </div>
  );
}
