"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Activity, CalendarClock, Cable, History, Lock, Pause, Play, PlayCircle, Table2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import {
  DButton,
  DTable,
  DTd,
  KeyValues,
  Notice,
  PageHeader,
  Panel,
  Pill,
  QueryState,
  StatusText,
  runTone,
} from "@/components/desktop/kit";
import { RunProgress } from "@/components/desktop/run";
import { ApiError, api } from "@/lib/api";
import {
  SYNC_KIND,
  SYNC_MODE,
  count,
  isActive,
  gateReason,
  localTime,
  relative,
  useDesktopStatus,
  useJobs,
  useScheduler,
  useSyncStates,
  type DesktopStatus,
  type SchedulerState,
} from "@/lib/desktop";
import { can, useMe } from "@/lib/session";
import { tr } from "@/lib/i18n";

const INTERVALS = [12, 24, 48, 72, 168];

function ScheduleControls({
  state,
  canManage,
  onQueued,
}: {
  state: SchedulerState;
  canManage: boolean;
  onQueued: (runId: string) => void;
}) {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<{ tone: "ok" | "bad" | "warn"; text: string } | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["desktop"] });

  const update = useMutation({
    mutationFn: (body: Partial<Pick<SchedulerState, "enabled" | "paused" | "interval_hours">>) =>
      api<SchedulerState>(`/desktop/scheduler/${SYNC_KIND}`, { method: "PATCH", body }),
    onSuccess: () => {
      setMessage(null);
      void refresh();
    },
    onError: (e) => setMessage({ tone: "bad", text: e instanceof ApiError ? e.message: tr("Update failed") }),
  });

  const run = useMutation({
    mutationFn: () =>
      api<{ run_id: string }>(`/desktop/scheduler/${SYNC_KIND}/run`, { method: "POST" }),
    onSuccess: (body) => {
      setMessage({ tone: "ok", text: tr("Manual run queued. Its progress is shown under Run progress.") });
      onQueued(body.run_id);
      void refresh();
    },
    onError: (e) => {
      setMessage({
        tone: e instanceof ApiError && e.code === "sync_blocked" ? "warn" : "bad",
        text: e instanceof ApiError ? e.message: tr("Request failed"),
      });
      void refresh();
    },
  });

  const busy = update.isPending || run.isPending;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {state.enabled ? (
          <DButton disabled={!canManage || busy} onClick={() => update.mutate({ enabled: false })}>
            {tr("Disable scheduler")}
          </DButton>
        ) : (
          <DButton variant="primary" disabled={!canManage || busy} onClick={() => update.mutate({ enabled: true })}>
            {tr("Enable scheduler")}
          </DButton>
        )}
        {state.paused ? (
          <DButton disabled={!canManage || busy} onClick={() => update.mutate({ paused: false })}>
            <Play className="size-3.5" /> {tr("Resume")}
          </DButton>
        ) : (
          <DButton disabled={!canManage || busy || !state.enabled} onClick={() => update.mutate({ paused: true })}>
            <Pause className="size-3.5" /> {tr("Pause")}
          </DButton>
        )}
        <label className="ml-2 flex items-center gap-2 text-sm text-zinc-400">
          {tr("Interval")}
          <select
            className="h-8 rounded-md border border-white/10 bg-zinc-900 px-2 text-sm text-zinc-200 disabled:opacity-40"
            value={state.interval_hours}
            disabled={!canManage || busy}
            onChange={(e) => update.mutate({ interval_hours: Number(e.target.value) })}
          >
            {[...new Set([...INTERVALS, state.interval_hours])].sort((a, b) => a - b).map((h) => (
              <option key={h} value={h}>
                {h % 24 === 0 ? `every ${h / 24} day${h === 24 ? "" : "s"}` : `every ${h} hours`}
              </option>
            ))}
          </select>
        </label>
        <DButton className="ml-auto" disabled={!canManage || busy} onClick={() => run.mutate()}>
          <PlayCircle className="size-3.5" /> {tr("Start manual sync")}
        </DButton>
      </div>
      {!canManage ? (
        <p className="text-xs text-zinc-500">{tr("Changing the schedule or starting a run requires the super administrator role.")}</p>
      ) : null}
      {message ? <Notice tone={message.tone}>{message.text}</Notice> : null}
    </div>
  );
}

function DataSource({ sync, interval }: { sync: DesktopStatus["sync"]; interval: number }) {
  const mode = SYNC_MODE[sync.mode];
  const contracts = Object.entries(sync.export.contract_versions);
  return (
    <div className="space-y-3">
      <StatusText tone={mode.tone}>{mode.label}</StatusText>
      <p className="text-sm text-zinc-400">{mode.detail}</p>
      <KeyValues
        rows={[
          ["Source", sync.source ? sync.source.name : "—"],
          ["Export host", sync.export.host ?? "not configured"],
          ["Service key", sync.export.key_configured ? "configured (stored server-side)" : "not configured"],
          [
            "Active contracts",
            contracts.length ? contracts.map(([d, v]) => `${d} ${v}`).join(", ") : "none",
          ],
          ["Interval", `every ${interval} hours`],
        ]}
      />
      <p className="text-xs text-zinc-500">
        The URL and key are set in the stack&apos;s .env by an administrator, never in this window; the app never
        receives the key.
      </p>
    </div>
  );
}

export default function SyncPage() {
  const me = useMe();
  const scheduler = useScheduler();
  const jobs = useJobs(SYNC_KIND, 50);
  const states = useSyncStates();
  const state = scheduler.data?.find((k) => k.kind === SYNC_KIND);
  const canManage = can(me.data, "system:manage");
  const status = useDesktopStatus();
  const [selected, setSelected] = useState<string | null>(null);
  // Follow the active run, else the newest one, unless the user picked a run.
  const shownRun = selected ?? jobs.data?.find((r) => isActive(r.status))?.id ?? jobs.data?.[0]?.id ?? null;

  return (
    <>
      <PageHeader
        title={tr("Synchronization")}
        subtitle={tr("Incremental pull from IlmIldizi eduexport on a persistent schedule. Times are shown in this computer's local time.")}
      />
      <QueryState isPending={scheduler.isPending} error={scheduler.error} />
      {state ? (
        <div className="grid grid-cols-12 gap-4">
          {status.data ? (
            <Panel title={tr("Data source")} icon={<Cable className="size-3.5" />} className="col-span-12">
              <DataSource sync={status.data.sync} interval={state.interval_hours} />
            </Panel>
          ) : null}
          <Panel title={tr("Schedule")} icon={<CalendarClock className="size-3.5" />} className="col-span-12 lg:col-span-7">
            <div className="mb-4 grid grid-cols-2 gap-4">
              <KeyValues
                rows={[
                  [
                    "Scheduler",
                    <StatusText key="s" tone={!state.enabled ? "idle" : state.paused ? "warn" : "ok"}>
                      {!state.enabled ? "disabled" : state.paused ? "paused" : "enabled"}
                    </StatusText>,
                  ],
                  ["Interval", `${state.interval_hours} hours`],
                  ["Consecutive failures", String(state.consecutive_failures)],
                ]}
              />
              <KeyValues
                rows={[
                  ["Last successful run", `${localTime(state.last_success_at)}`],
                  [
                    "Next run",
                    state.enabled && !state.paused
                      ? `${localTime(state.next_run_at)} (${relative(state.next_run_at)})`
                      : "—",
                  ],
                  ["Settings changed", localTime(state.updated_at)],
                ]}
              />
            </div>
            <ScheduleControls state={state} canManage={canManage} onQueued={setSelected} />
          </Panel>

          <Panel title={tr("Approval gate")} icon={<Lock className="size-3.5" />} className="col-span-12 lg:col-span-5">
            {state.gate.allowed ? (
              <div className="space-y-2">
                <StatusText tone="ok">{tr("All conditions met")}</StatusText>
                <p className="text-sm text-zinc-400">
                  Source is {state.gate.synthetic ? "synthetic" : "approved real data"}; every record dataset has an active contract.
                </p>
              </div>
            ) : (
              <div className="space-y-3">
                <StatusText tone="warn">{tr("Synchronization is blocked")}</StatusText>
                <ul className="space-y-1.5 text-sm text-zinc-300">
                  {state.gate.reasons.map((r) => (
                    <li key={r} className="flex gap-2">
                      <span className="text-amber-400">•</span>
                      {gateReason(r)}
                    </li>
                  ))}
                </ul>
                <p className="text-xs text-zinc-500">
                  Blocked attempts are recorded in the history. The gate is never bypassed; changing it requires
                  server-side configuration and approval, not this screen.
                </p>
              </div>
            )}
          </Panel>

          <Panel
            title={tr("Run progress")}
            icon={<Activity className="size-3.5" />}
            className="col-span-12"
            action={
              selected ? (
                <button type="button" onClick={() => setSelected(null)} className="text-xs text-emerald-400 hover:underline">
                  {tr("Follow latest run")}
                </button>
              ) : null
            }
          >
            {shownRun ? (
              <RunProgress key={shownRun} runId={shownRun} worker={status.data?.worker.state} />
            ) : (
              <p className="text-sm text-zinc-500">{tr("No run recorded yet.")}</p>
            )}
          </Panel>
          <Panel title={tr("Checkpoints")} icon={<Table2 className="size-3.5" />} className="col-span-12">
            <QueryState isPending={states.isPending} error={states.error} />
            {states.data ? (
              <DTable
                head={["Source", "Dataset", "Cursor", "Contract", "Records", "Last success", tr("Last error")]}
                empty={states.data.length === 0 ? tr("No dataset has been synchronized yet.") : undefined}
              >
                {states.data.map((row) => (
                  <tr key={`${row.source}-${row.dataset}`}>
                    <DTd>
                      {row.source} {row.is_synthetic ? <Pill tone="info">{tr("synthetic")}</Pill> : null}
                    </DTd>
                    <DTd className="font-mono text-xs">{row.dataset}</DTd>
                    <DTd className="font-mono text-xs">
                      {row.cursor ?? "start"}
                      {row.pending ? <Pill tone="warn">{tr("import pending")}</Pill> : null}
                    </DTd>
                    <DTd className="font-mono text-xs">{row.contract_version ?? "—"}</DTd>
                    <DTd className="font-mono tabular-nums">{count(row.records_synced)}</DTd>
                    <DTd>{localTime(row.last_success_at)}</DTd>
                    <DTd className="max-w-xs break-words text-rose-300">{row.last_error ?? ""}</DTd>
                  </tr>
                ))}
              </DTable>
            ) : null}
          </Panel>

          <Panel
            title={tr("Job history")}
            icon={<History className="size-3.5" />}
            className="col-span-12"
            action={
              <Link href={`/desktop/logs/?component=${SYNC_KIND}`} className="text-xs text-emerald-400 hover:underline">
                {tr("View logs")}
              </Link>
            }
          >
            <QueryState isPending={jobs.isPending} error={jobs.error} />
            {jobs.data ? (
              <DTable
                head={["Status", "Trigger", "Started", "Finished", "Imported", "Error"]}
                empty={jobs.data.length === 0 ? tr("No run recorded yet.") : undefined}
              >
                {jobs.data.map((run) => {
                  const datasets = Array.isArray(run.result["datasets"])
                    ? (run.result["datasets"] as { records?: number }[])
                    : [];
                  const imported = datasets.reduce((n, d) => n + (d.records ?? 0), 0);
                  return (
                    <tr key={run.id} className={run.id === shownRun ? "bg-white/[0.04]" : undefined}>
                      <DTd>
                        <button
                          type="button"
                          onClick={() => setSelected(run.id)}
                          aria-label={`Show progress of the run started ${localTime(run.started_at ?? run.created_at)}`}
                          className="rounded hover:ring-1 hover:ring-white/20"
                        >
                          <Pill tone={runTone(run.status)}>{run.status}</Pill>
                        </button>
                      </DTd>
                      <DTd>{run.trigger}</DTd>
                      <DTd>{localTime(run.started_at ?? run.created_at)}</DTd>
                      <DTd>{localTime(run.finished_at)}</DTd>
                      <DTd className="font-mono tabular-nums">{datasets.length ? count(imported) : "—"}</DTd>
                      <DTd className="max-w-md break-words text-zinc-400">{run.error_message ?? ""}</DTd>
                    </tr>
                  );
                })}
              </DTable>
            ) : null}
          </Panel>
        </div>
      ) : null}
    </>
  );
}
