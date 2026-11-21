"use client";

import { AlertTriangle, BrainCircuit, CalendarClock, Cpu, Database, HardDrive, RefreshCw } from "lucide-react";
import Link from "next/link";
import {
  KeyValues,
  Notice,
  PageHeader,
  Panel,
  Pill,
  QueryState,
  Stat,
  StatusText,
  runTone,
  type Tone,
} from "@/components/desktop/kit";
import {
  SYNC_MODE,
  SYNC_KIND,
  bytes,
  count,
  localTime,
  relative,
  useDesktopStatus,
  useHost,
  useScheduler,
  useJobDetail,
} from "@/lib/desktop";
import { MODEL_TASK_LABEL, type ModelTask } from "@/lib/ml";
import { tr } from "@/lib/i18n";

/** The step an active run is on, from its progress events. */
function CurrentStep({ runId }: { runId: string }) {
  const detail = useJobDetail(runId);
  const progress = detail.data?.progress;
  if (!progress) return null;
  return (
    <p className="text-xs text-zinc-500">
      {progress.current_step ? `Step: ${progress.current_step} · ` : ""}
      {count(progress.records)} records imported
    </p>
  );
}

function serviceTone(healthy: boolean | undefined): Tone {
  return healthy === undefined ? "idle" : healthy ? "ok" : "bad";
}

export default function OverviewPage() {
  const status = useDesktopStatus();
  const scheduler = useScheduler();
  const host = useHost();
  const s = status.data;
  const sync = scheduler.data?.find((k) => k.kind === SYNC_KIND);

  return (
    <>
      <PageHeader
        title={tr("Overview")}
        subtitle={s ? `Updated ${localTime(s.generated_at)} · API ${s.version}` : tr("Live state of the local platform")}
      />
      <QueryState isPending={status.isPending} error={status.error} />
      {s ? (
        <div className="grid grid-cols-12 gap-4">
          <Panel title={tr("Worker")} icon={<Cpu className="size-3.5" />} className="col-span-12 lg:col-span-4">
            <div className="space-y-3">
              <StatusText
                tone={
                  s.worker.state === "running" ? "ok" : s.worker.state === "unknown" ? "idle" : "bad"
                }
              >
                {s.worker.state === "unknown" ? tr("No heartbeat recorded yet") : s.worker.state}
              </StatusText>
              <KeyValues
                rows={[
                  ["Last heartbeat", relative(s.worker.last_seen_at)],
                  ["Running since", localTime(s.worker.started_at)],
                  ["Active jobs", count(s.worker.active_jobs)],
                ]}
              />
            </div>
          </Panel>

          <Panel title={tr("Databases")} icon={<Database className="size-3.5" />} className="col-span-12 lg:col-span-4">
            <div className="space-y-2">
              {(
                [
                  ["PostgreSQL", s.services.postgres],
                  ["ClickHouse", s.services.clickhouse],
                  ["Redis (job queue)", s.services.redis],
                ] as const
              ).map(([name, svc]) => (
                <div key={name} className="flex items-center justify-between text-sm">
                  <StatusText tone={serviceTone(svc.healthy)}>{name}</StatusText>
                  <span className="text-zinc-500">
                    {svc.healthy ? (svc.bytes != null ? bytes(svc.bytes) : "healthy") : "unreachable"}
                  </span>
                </div>
              ))}
            </div>
          </Panel>

          <Panel title={tr("Machine")} icon={<HardDrive className="size-3.5" />} className="col-span-12 lg:col-span-4">
            {host.data ? (
              <div className="grid grid-cols-2 gap-4">
                <Stat
                  label="CPU"
                  value={host.data.cpuUsage === null ? "…" : `${Math.round(host.data.cpuUsage * 100)}%`}
                  hint={`${host.data.cpuCount} threads`}
                />
                <Stat
                  label={tr("Memory free")}
                  value={bytes(host.data.memoryFreeBytes)}
                  hint={`of ${bytes(host.data.memoryTotalBytes)}`}
                />
                <Stat
                  label={tr("Disk free")}
                  value={host.data.disk ? bytes(host.data.disk.freeBytes) : "—"}
                  hint={host.data.disk ? `of ${bytes(host.data.disk.totalBytes)}` : undefined}
                />
                <Stat label={tr("PostgreSQL size")} value={bytes(s.services.postgres.bytes)} />
              </div>
            ) : (
              <p className="text-sm text-zinc-500">{tr("Machine metrics are available in the desktop app.")}</p>
            )}
          </Panel>

          <Panel
            title={tr("Synchronization")}
            icon={<RefreshCw className="size-3.5" />}
            className="col-span-12 lg:col-span-8"
            action={
              <Link href="/desktop/sync/" className="text-xs text-emerald-400 hover:underline">
                {tr("Open")}
              </Link>
            }
          >
            <div className="grid grid-cols-2 gap-5 md:grid-cols-4">
              <Stat label={tr("Last successful sync")} value={relative(s.sync.last_success_at)} hint={localTime(s.sync.last_success_at)} />
              <Stat
                label={tr("Next scheduled")}
                value={
                  !sync
                    ? "—"
                    : !sync.enabled
                      ? "disabled"
                      : sync.paused
                        ? "paused"
                        : relative(sync.next_run_at)
                }
                hint={sync?.enabled && !sync.paused ? localTime(sync.next_run_at) : undefined}
              />
              <Stat label={tr("Records imported")} value={count(s.sync.records_synced)} hint={`${s.sync.datasets} dataset checkpoints`} />
              <Stat
                label={tr("Source")}
                value={s.sync.source ? s.sync.source.name : "not configured"}
                hint={SYNC_MODE[s.sync.mode].label}
              />
            </div>
            {sync && !sync.gate.allowed ? (
              <div className="mt-4">
                <Notice tone="warn">
                  Synchronization is blocked by the approval gate ({sync.gate.reasons.length} reason
                  {sync.gate.reasons.length === 1 ? "" : "s"}). See Synchronization for details.
                </Notice>
              </div>
            ) : null}
          </Panel>

          <Panel title={tr("Current job")} icon={<CalendarClock className="size-3.5" />} className="col-span-12 lg:col-span-4">
            {s.jobs.active.length === 0 ? (
              <p className="text-sm text-zinc-500">{tr("No job is running.")}</p>
            ) : (
              <ul className="space-y-2">
                {s.jobs.active.map((run) => (
                  <li key={run.id} className="space-y-1 text-sm">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-zinc-200">{run.kind}</span>
                      <span className="flex items-center gap-2">
                        <Pill tone={runTone(run.status)}>{run.status}</Pill>
                        <span className="text-xs text-zinc-500">{relative(run.started_at ?? run.created_at)}</span>
                      </span>
                    </div>
                    <CurrentStep runId={run.id} />
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title={tr("Last error")} icon={<AlertTriangle className="size-3.5" />} className="col-span-12 lg:col-span-6">
            {s.jobs.last_failure || s.sync.last_error ? (
              <div className="space-y-3 text-sm">
                {s.jobs.last_failure ? (
                  <div>
                    <p className="flex items-center gap-2">
                      <Pill tone={runTone(s.jobs.last_failure.status)}>{s.jobs.last_failure.status}</Pill>
                      <span className="font-mono text-zinc-300">{s.jobs.last_failure.kind}</span>
                      <span className="text-xs text-zinc-500">{localTime(s.jobs.last_failure.finished_at)}</span>
                    </p>
                    <p className="mt-1 break-words text-zinc-400">{s.jobs.last_failure.error_message ?? "—"}</p>
                  </div>
                ) : null}
                {s.sync.last_error ? (
                  <div>
                    <p className="text-xs text-zinc-500">
                      Sync checkpoint {s.sync.last_error.dataset} · {localTime(s.sync.last_error.at)}
                    </p>
                    <p className="mt-1 break-words text-zinc-400">{s.sync.last_error.message}</p>
                  </div>
                ) : null}
              </div>
            ) : (
              <p className="text-sm text-zinc-500">{tr("No failed job recorded.")}</p>
            )}
          </Panel>

          <Panel title={tr("ML engine")} icon={<BrainCircuit className="size-3.5" />} className="col-span-12 lg:col-span-6">
            {Object.keys(s.ml.tasks).length === 0 ? (
              <p className="text-sm text-zinc-500">{tr("No model versions trained yet.")}</p>
            ) : (
              <div className="space-y-2">
                {Object.entries(s.ml.tasks).map(([task, t]) => (
                  <div key={task} className="flex items-center justify-between text-sm">
                    <span className="text-zinc-300">{MODEL_TASK_LABEL[task as ModelTask] ?? task}</span>
                    <span className="flex gap-2">
                      <Pill tone={t.deployed > 0 ? "ok" : "idle"}>{t.deployed} deployed</Pill>
                      <Pill>{t.versions} versions</Pill>
                      {t.training > 0 ? <Pill tone="info">{t.training} training</Pill> : null}
                    </span>
                  </div>
                ))}
              </div>
            )}
            <p className="mt-3 text-xs text-zinc-500">
              Models load on demand per request; nothing is held in memory while idle.
            </p>
          </Panel>
        </div>
      ) : null}
    </>
  );
}
