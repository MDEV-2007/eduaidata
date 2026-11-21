"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Boxes, Cpu, ListChecks } from "lucide-react";
import Link from "next/link";
import {
  DTable,
  DTd,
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
import { api } from "@/lib/api";
import {
  POLL_MS,
  bridge,
  bytes,
  localTime,
  relative,
  useDesktopStatus,
  useHost,
  useStack,
  type JobEvent,
} from "@/lib/desktop";
import { tr } from "@/lib/i18n";

function Meter({ value }: { value: number | null }) {
  const pct = value === null ? 0 : Math.round(value * 100);
  const color = pct > 90 ? "bg-rose-500" : pct > 75 ? "bg-amber-400" : "bg-emerald-400";
  return (
    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
      <div className={`h-full ${color} transition-[width] duration-500`} style={{ width: `${pct}%` }} />
    </div>
  );
}

function containerTone(state: string, health: string | null): Tone {
  if (state !== "running") return state === "exited" ? "warn" : "bad";
  if (health === "unhealthy") return "bad";
  if (health === "starting") return "info";
  return "ok";
}

export default function SystemPage() {
  const host = useHost();
  const stack = useStack();
  const status = useDesktopStatus();
  const errors = useQuery({
    queryKey: ["desktop", "events", "errors"],
    queryFn: async () =>
      (await api<{ items: JobEvent[] }>("/desktop/events", { query: { level: "error", limit: 10 } })).items,
    refetchInterval: POLL_MS,
  });
  const h = host.data;
  const memUsed = h ? 1 - h.memoryFreeBytes / h.memoryTotalBytes : null;
  const diskUsed = h?.disk ? 1 - h.disk.freeBytes / h.disk.totalBytes : null;

  return (
    <>
      <PageHeader title={tr("System Monitor")} subtitle={tr("This computer, the Docker stack and the background worker.")} />
      {!bridge() ? (
        <Notice tone="idle">{tr("Machine and container metrics are available only in the desktop app.")}</Notice>
      ) : null}
      <div className="mt-4 grid grid-cols-12 gap-4">
        <Panel title={tr("Machine")} icon={<Cpu className="size-3.5" />} className="col-span-12">
          {h ? (
            <div className="grid grid-cols-1 gap-6 md:grid-cols-3">
              <div>
                <Stat label="CPU" value={h.cpuUsage === null ? "measuring…" : `${Math.round(h.cpuUsage * 100)}%`} hint={`${h.cpuCount} threads · up ${Math.floor(h.uptimeSeconds / 3600)} h`} />
                <Meter value={h.cpuUsage} />
              </div>
              <div>
                <Stat label={tr("Memory")} value={`${bytes(h.memoryTotalBytes - h.memoryFreeBytes)} used`} hint={`of ${bytes(h.memoryTotalBytes)}`} />
                <Meter value={memUsed} />
              </div>
              <div>
                <Stat
                  label={tr("Disk (app data drive)")}
                  value={h.disk ? `${bytes(h.disk.freeBytes)} free` : "—"}
                  hint={h.disk ? `of ${bytes(h.disk.totalBytes)}` : undefined}
                />
                <Meter value={diskUsed} />
              </div>
            </div>
          ) : (
            <QueryState isPending={host.isPending && bridge() !== null} error={host.error} />
          )}
        </Panel>

        <Panel title={tr("Containers")} icon={<Boxes className="size-3.5" />} className="col-span-12 lg:col-span-6">
          {stack.data ? (
            stack.data.available ? (
              <DTable head={["Service", "State"]} empty={stack.data.services.length === 0 ? tr("No containers created.") : undefined}>
                {stack.data.services.map((s) => (
                  <tr key={s.service}>
                    <DTd className="font-mono text-xs">{s.service}</DTd>
                    <DTd>
                      <StatusText tone={containerTone(s.state, s.health)}>
                        {s.health ? `${s.state} · ${s.health}` : s.state}
                      </StatusText>
                    </DTd>
                  </tr>
                ))}
              </DTable>
            ) : (
              <Notice tone="bad">
                {stack.data.error === "stack_not_configured"
                  ? tr("The stack folder is not configured.")
                  : `Docker is not available: ${stack.data.error}`}
              </Notice>
            )
          ) : (
            <QueryState isPending={stack.isPending && bridge() !== null} error={stack.error} />
          )}
        </Panel>

        <Panel title={tr("Worker and jobs")} icon={<ListChecks className="size-3.5" />} className="col-span-12 lg:col-span-6">
          <QueryState isPending={status.isPending} error={status.error} />
          {status.data ? (
            <div className="space-y-4">
              <div className="grid grid-cols-3 gap-4">
                <Stat
                  label={tr("Worker")}
                  value={status.data.worker.state}
                  tone={status.data.worker.state === "running" ? "ok" : status.data.worker.state === "unknown" ? "idle" : "bad"}
                />
                <Stat label={tr("Heartbeat")} value={relative(status.data.worker.last_seen_at)} />
                <Stat label={tr("Active jobs")} value={status.data.jobs.active.length} />
              </div>
              {status.data.jobs.active.length > 0 ? (
                <DTable head={["Job", "Status", "Started", "Heartbeat"]}>
                  {status.data.jobs.active.map((run) => (
                    <tr key={run.id}>
                      <DTd className="font-mono text-xs">{run.kind}</DTd>
                      <DTd>
                        <Pill tone={runTone(run.status)}>{run.status}</Pill>
                      </DTd>
                      <DTd>{localTime(run.started_at ?? run.created_at)}</DTd>
                      <DTd>{relative(run.heartbeat_at)}</DTd>
                    </tr>
                  ))}
                </DTable>
              ) : (
                <p className="text-sm text-zinc-500">{tr("No job is running.")}</p>
              )}
              <div className="grid grid-cols-3 gap-2 text-sm">
                {(["postgres", "clickhouse", "redis"] as const).map((k) => (
                  <StatusText key={k} tone={status.data.services[k].healthy ? "ok" : "bad"}>
                    {k}
                  </StatusText>
                ))}
              </div>
            </div>
          ) : null}
        </Panel>

        <Panel
          title={tr("Recent errors")}
          icon={<AlertTriangle className="size-3.5" />}
          className="col-span-12"
          action={
            <Link href="/desktop/logs/" className="text-xs text-emerald-400 hover:underline">
              {tr("All logs")}
            </Link>
          }
        >
          <QueryState isPending={errors.isPending} error={errors.error} />
          {errors.data ? (
            <DTable head={["Time", "Component", "Event", "Details"]} empty={errors.data.length === 0 ? tr("No errors recorded.") : undefined}>
              {errors.data.map((e) => (
                <tr key={e.id}>
                  <DTd className="whitespace-nowrap">{localTime(e.ts)}</DTd>
                  <DTd className="font-mono text-xs">{e.component}</DTd>
                  <DTd className="font-mono text-xs">{e.event}</DTd>
                  <DTd className="max-w-xl break-words text-zinc-400">
                    {typeof e.details["error"] === "string" ? e.details["error"] : ""}
                  </DTd>
                </tr>
              ))}
            </DTable>
          ) : null}
        </Panel>
      </div>
    </>
  );
}
