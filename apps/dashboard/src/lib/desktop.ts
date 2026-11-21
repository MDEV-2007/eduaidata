"use client";

/**
 * Desktop workstation data: typed clients for /api/v1/desktop/* and the Electron bridge
 * (window.eiDesktop). Every value shown in the desktop pages comes from here.
 */
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { isConnectivityError } from "@/lib/connection";
import { tr } from "@/lib/i18n";

// --- API types (apps/api/src/eduintel/modules/desktop) ---------------------------------

export type RunStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "skipped"
  | "blocked"
  | "interrupted";

export interface JobRun {
  id: string;
  kind: string;
  trigger: "schedule" | "manual" | "recovery";
  status: RunStatus;
  attempt: number;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
  error_code: string | null;
  error_message: string | null;
  result: Record<string, unknown>;
}

export interface JobEvent {
  id: number;
  ts: string;
  level: "debug" | "info" | "warning" | "error";
  component: string;
  event: string;
  run_id: string | null;
  details: Record<string, unknown>;
}

export type StepState = "running" | "done" | "failed" | "stopped";

export interface RunStep {
  step: string;
  state: StepState;
  records: number;
  batches: number;
  received: number;
  duplicates: number;
  rejected: number;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export type SyncMode = "synthetic" | "not_configured" | "real_not_approved" | "real_approved";

/** What kind of data this computer can receive. Approval is not proof of a connection. */
export const SYNC_MODE: Record<SyncMode, { label: string; tone: "ok" | "warn" | "idle" | "info"; detail: string }> = {
  synthetic: {
    label: tr("Synthetic source"),
    tone: "info",
    detail: tr("The configured source serves synthetic data. Nothing on this computer is real learner data."),
  },
  not_configured: {
    label: tr("No export source configured"),
    tone: "idle",
    detail: tr("The eduexport URL and service key are not set. Local data keeps working offline; nothing is pulled."),
  },
  real_not_approved: {
    label: tr("Real source configured, not approved"),
    tone: "warn",
    detail: tr("Real learner data stays blocked until the legal basis, agreements and written approval exist."),
  },
  real_approved: {
    label: tr("Real source approved"),
    tone: "ok",
    detail: tr("Runs may pull real learner data. Whether a run succeeded is shown in the run history below."),
  },
};

export interface RunDetail {
  run: JobRun;
  progress: { steps: RunStep[]; current_step: string | null; records: number };
  events: JobEvent[];
  truncated: boolean;
}

export interface DesktopStatus {
  generated_at: string;
  version: string;
  services: Record<"postgres" | "clickhouse" | "redis", { healthy: boolean; bytes?: number | null }>;
  worker: {
    state: "running" | "stopped" | "unresponsive" | "unknown";
    worker_id?: string;
    version?: string;
    started_at?: string | null;
    last_seen_at: string | null;
    stopped_at?: string | null;
    active_jobs?: number;
  };
  sync: {
    mode: SyncMode;
    export: { host: string | null; key_configured: boolean; contract_versions: Record<string, string> };
    configured: boolean;
    real_data_approved: boolean;
    source: { name: string; is_synthetic: boolean; is_active: boolean } | null;
    datasets: number;
    records_synced: number;
    last_success_at: string | null;
    last_run_at: string | null;
    last_error: { dataset: string; message: string; at: string | null } | null;
  };
  jobs: { active: JobRun[]; last_failure: JobRun | null };
  ml: { tasks: Record<string, { versions: number; deployed: number; training: number }> };
  backup: {
    available: boolean;
    stale: boolean;
    generated_at?: string;
    last_backup?: { id: string; kind: string; status: string; created_at: string } | null;
    storage?: Record<string, unknown> | null;
  };
  storage: { object_store: string; event_retention_days: number };
}

export interface Gate {
  allowed: boolean;
  reasons: string[];
  synthetic: boolean | null;
}

export interface SchedulerState {
  kind: string;
  enabled: boolean;
  paused: boolean;
  interval_hours: number;
  last_success_at: string | null;
  next_run_at: string | null;
  last_run_id: string | null;
  consecutive_failures: number;
  updated_at: string | null;
  gate: Gate;
}

export interface SyncStateRow {
  source: string;
  is_synthetic: boolean;
  dataset: string;
  cursor: string | null;
  pending: boolean;
  contract_version: string | null;
  records_synced: number;
  last_run_at: string | null;
  last_success_at: string | null;
  last_error: string | null;
}

export const SYNC_KIND = "eduexport_sync";
export const POLL_MS = 15_000;
/** Polling while a job is queued or running. */
export const ACTIVE_POLL_MS = 2_000;

export function isActive(status: RunStatus): boolean {
  return status === "queued" || status === "running";
}

/** Human explanation of each gate reason (keys come from modules/scheduler). */
export function gateReason(reason: string): string {
  if (reason.startsWith("no_active_contract:")) {
    return `No active data contract for ${reason.split(":")[1]}.`;
  }
  const text: Record<string, string> = {
    source_not_configured: tr("No eduexport source is configured (EI_EDUEXPORT_* settings are empty)."),
    source_id_invalid: tr("The configured source id is not valid."),
    source_missing: tr("The configured data source does not exist."),
    source_inactive: tr("The data source is deactivated."),
    real_data_not_approved:
      tr("Real learner data is not approved. The legal basis, agreements and explicit operational approval are required first."),
  };
  return text[reason] ?? reason;
}

// --- Queries ------------------------------------------------------------------------------

export function useDesktopStatus() {
  return useQuery({
    queryKey: ["desktop", "status"],
    queryFn: () => api<DesktopStatus>("/desktop/status"),
    // While the API is unreachable the shell's reconnect loop drives the retries.
    retry: (count, error) => !isConnectivityError(error) && count < 2,
    refetchInterval: (query) =>
      isConnectivityError(query.state.error) && query.state.status === "error"
        ? false
        : (query.state.data?.jobs.active.length ?? 0) > 0
          ? ACTIVE_POLL_MS
          : POLL_MS,
  });
}

export function useScheduler() {
  return useQuery({
    queryKey: ["desktop", "scheduler"],
    queryFn: async () => (await api<{ items: SchedulerState[] }>("/desktop/scheduler")).items,
    refetchInterval: POLL_MS,
  });
}

export function useJobs(kind?: string, limit = 50) {
  return useQuery({
    queryKey: ["desktop", "jobs", kind ?? "all", limit],
    queryFn: async () =>
      (await api<{ items: JobRun[] }>("/desktop/jobs", { query: { kind, limit } })).items,
    refetchInterval: (query) =>
      query.state.data?.some((r) => isActive(r.status)) ? ACTIVE_POLL_MS : POLL_MS,
  });
}

/** One run with its step progress; polls quickly while the run is active. */
export function useJobDetail(runId: string | null) {
  return useQuery({
    queryKey: ["desktop", "job", runId],
    queryFn: () => api<RunDetail>(`/desktop/jobs/${runId}`),
    enabled: runId !== null,
    refetchInterval: (query) => {
      const run = query.state.data?.run;
      return run && isActive(run.status) ? ACTIVE_POLL_MS : false;
    },
  });
}

export function useSyncStates() {
  return useQuery({
    queryKey: ["desktop", "sync-states"],
    queryFn: async () => (await api<{ items: SyncStateRow[] }>("/desktop/sync-states")).items,
    refetchInterval: POLL_MS,
  });
}

// --- Electron bridge ---------------------------------------------------------------------

export interface StackStatus {
  available: boolean;
  services: { service: string; state: string; health: string | null }[];
  error: string | null;
}

export interface HostMetrics {
  cpuCount: number;
  cpuUsage: number | null;
  memoryTotalBytes: number;
  memoryFreeBytes: number;
  disk: { path: string; totalBytes: number; freeBytes: number } | null;
  uptimeSeconds: number;
}

export interface AppInfo {
  name: string;
  version: string;
  electron: string;
  platform: string;
  packaged: boolean;
  stackConfigured: boolean;
}

export interface DesktopSettings {
  closeToTray: boolean;
  startMinimized: boolean;
  apiPort: number;
  stackConfigured: boolean;
  stackDir: string | null;
}

export interface ServicesResult {
  ok: boolean;
  cancelled?: boolean;
  message?: string;
}

export interface ChooseStackResult {
  ok: boolean;
  cancelled?: boolean;
  error?: string;
  stackDir?: string;
}

export interface AutostartState {
  supported?: boolean;
  enabled: boolean;
  ok?: boolean;
  cancelled?: boolean;
  error?: string;
}

export interface WorkerActionResult {
  ok: boolean;
  cancelled?: boolean;
  error?: string;
}

export interface DesktopBridge {
  appInfo(): Promise<AppInfo>;
  getSettings(): Promise<DesktopSettings>;
  setSettings(patch: { closeToTray?: boolean; startMinimized?: boolean }): Promise<unknown>;
  stackStatus(): Promise<StackStatus>;
  startWorker(): Promise<WorkerActionResult>;
  stopWorker(): Promise<WorkerActionResult>;
  hostMetrics(): Promise<HostMetrics>;
  ensureStack(): Promise<ServicesResult>;
  chooseStackFolder(): Promise<ChooseStackResult>;
  getAutostart(): Promise<AutostartState>;
  setAutostart(enabled: boolean): Promise<AutostartState>;
}

declare global {
  interface Window {
    eiDesktop?: DesktopBridge;
  }
}

/** The Electron bridge, or null in a normal browser. */
export function bridge(): DesktopBridge | null {
  return typeof window !== "undefined" && window.eiDesktop ? window.eiDesktop : null;
}

export function useStack() {
  return useQuery({
    queryKey: ["bridge", "stack"],
    queryFn: () => bridge()!.stackStatus(),
    enabled: bridge() !== null,
    refetchInterval: POLL_MS,
  });
}

export function useHost() {
  return useQuery({
    queryKey: ["bridge", "host"],
    queryFn: () => bridge()!.hostMetrics(),
    enabled: bridge() !== null,
    refetchInterval: 5_000,
  });
}

export function useAppInfo() {
  return useQuery({
    queryKey: ["bridge", "app"],
    queryFn: () => bridge()!.appInfo(),
    enabled: bridge() !== null,
    staleTime: Infinity,
  });
}

// --- Formatting --------------------------------------------------------------------------

/** Local (Windows) time, e.g. "20 Nov 2026, 14:05". */
export function localTime(value: string | null | undefined): string {
  if (!value) return "—";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(value),
  );
}

export function relative(value: string | null | undefined, now = Date.now()): string {
  if (!value) return "never";
  const seconds = Math.round((new Date(value).getTime() - now) / 1000);
  const abs = Math.abs(seconds);
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  if (abs < 60) return rtf.format(seconds, "second");
  if (abs < 3600) return rtf.format(Math.round(seconds / 60), "minute");
  if (abs < 86_400) return rtf.format(Math.round(seconds / 3600), "hour");
  return rtf.format(Math.round(seconds / 86_400), "day");
}

export function bytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let n = value;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

export function count(value: number | null | undefined): string {
  return value === null || value === undefined ? "—" : value.toLocaleString();
}
