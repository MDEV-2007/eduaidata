"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Boxes, Download, Monitor, Power, RefreshCw, Server, Wrench } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import {
  DButton,
  KeyValues,
  Notice,
  PageHeader,
  Panel,
  QueryState,
  StatusText,
} from "@/components/desktop/kit";
import { ServicesActions } from "@/components/desktop/services";
import { cn } from "@/components/ui";
import {
  SYNC_KIND,
  bridge,
  localTime,
  useAppInfo,
  useDesktopStatus,
  useHost,
  useScheduler,
  useStack,
  type DesktopSettings,
  type WorkerActionResult,
} from "@/lib/desktop";
import { can, useMe } from "@/lib/session";
import { tr } from "@/lib/i18n";

function Toggle({
  checked,
  disabled,
  onChange,
  label,
  hint,
}: {
  checked: boolean;
  disabled?: boolean;
  onChange: (value: boolean) => void;
  label: string;
  hint: string;
}) {
  return (
    <label className={cn("flex items-start justify-between gap-6 py-2", disabled && "opacity-40")}>
      <span>
        <span className="block text-sm text-zinc-200">{label}</span>
        <span className="block text-xs text-zinc-500">{hint}</span>
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={cn(
          "relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors",
          checked ? "bg-emerald-500" : "bg-zinc-700",
        )}
      >
        <span
          className={cn(
            "absolute top-0.5 size-4 rounded-full bg-white transition-[left]",
            checked ? "left-[18px]" : "left-0.5",
          )}
        />
      </button>
    </label>
  );
}

function AppSettings() {
  const queryClient = useQueryClient();
  const b = bridge();
  const settings = useQuery({
    queryKey: ["bridge", "settings"],
    queryFn: () => b!.getSettings(),
    enabled: b !== null,
  });
  const save = useMutation({
    mutationFn: (patch: Partial<Pick<DesktopSettings, "closeToTray" | "startMinimized">>) => b!.setSettings(patch),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["bridge", "settings"] }),
  });
  if (!b) return <p className="text-sm text-zinc-500">{tr("Available in the desktop app.")}</p>;
  if (!settings.data) return <QueryState isPending={settings.isPending} error={settings.error} />;
  return (
    <div className="divide-y divide-white/[0.05]">
      <Toggle
        label={tr("Keep running in the tray when the window closes")}
        hint={tr("Closing the window never stops the background worker either way.")}
        checked={settings.data.closeToTray}
        disabled={save.isPending}
        onChange={(v) => save.mutate({ closeToTray: v })}
      />
      <Toggle
        label={tr("Start minimized")}
        hint={tr("Open only the tray icon when the app starts.")}
        checked={settings.data.startMinimized}
        disabled={save.isPending}
        onChange={(v) => save.mutate({ startMinimized: v })}
      />
    </div>
  );
}

function BackgroundServices() {
  const queryClient = useQueryClient();
  const b = bridge();
  const settings = useQuery({
    queryKey: ["bridge", "settings"],
    queryFn: () => b!.getSettings(),
    enabled: b !== null,
  });
  const autostart = useQuery({
    queryKey: ["bridge", "autostart"],
    queryFn: () => b!.getAutostart(),
    enabled: b !== null,
  });
  const [error, setError] = useState<string | null>(null);
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => b!.setAutostart(enabled),
    onSuccess: (r) => {
      setError(r.ok || r.cancelled ? null : (r.error ?? tr("Failed.")));
      void queryClient.invalidateQueries({ queryKey: ["bridge", "autostart"] });
    },
  });
  if (!b) return <p className="text-sm text-zinc-500">{tr("Available in the desktop app.")}</p>;
  if (!settings.data) return <QueryState isPending={settings.isPending} error={settings.error} />;
  return (
    <div className="space-y-4">
      <KeyValues
        rows={[
          ["Stack folder", <span key="d" className="break-all font-mono text-xs">{settings.data.stackDir ?? "not configured"}</span>],
          ["Local API", `127.0.0.1:${settings.data.apiPort} (HTTP_PORT of the stack)`],
        ]}
      />
      <Toggle
        label={tr("Start the services automatically")}
        hint={tr("A Windows scheduled task for your account starts the existing containers after sign-in and every 6 hours. No administrator rights; nothing is built or deleted.")}
        checked={autostart.data?.enabled ?? false}
        disabled={!autostart.data?.supported || toggle.isPending || !settings.data.stackConfigured}
        onChange={(v) => toggle.mutate(v)}
      />
      {error ? <Notice tone="bad">{error}</Notice> : null}
      <ServicesActions />
      <p className="text-xs text-zinc-500">
        Docker Desktop must start by itself as well: enable “Start Docker Desktop when you sign in” in its settings.
        The folder is chosen in a Windows dialog; the page never supplies a path.
      </p>
    </div>
  );
}

function WorkerControls() {
  const queryClient = useQueryClient();
  const stack = useStack();
  const [result, setResult] = useState<WorkerActionResult | null>(null);
  const b = bridge();
  const action = useMutation({
    mutationFn: (kind: "start" | "stop") => (kind === "start" ? b!.startWorker() : b!.stopWorker()),
    onSuccess: (r) => {
      setResult(r);
      void queryClient.invalidateQueries({ queryKey: ["bridge", "stack"] });
      void queryClient.invalidateQueries({ queryKey: ["desktop", "status"] });
    },
  });
  if (!b) return <p className="text-sm text-zinc-500">{tr("Available in the desktop app.")}</p>;
  const worker = stack.data?.services.find((s) => s.service === "worker");
  return (
    <div className="space-y-3">
      <StatusText tone={worker?.state === "running" ? "ok" : worker ? "warn" : "idle"}>
        Worker container: {worker ? worker.state : stack.data?.available === false ? tr("Docker unavailable") : "not created"}
      </StatusText>
      <div className="flex gap-2">
        <DButton disabled={action.isPending} onClick={() => action.mutate("start")}>
          <Power className="size-3.5" /> {tr("Start worker")}
        </DButton>
        <DButton variant="danger" disabled={action.isPending} onClick={() => action.mutate("stop")}>
          <Power className="size-3.5" /> {tr("Stop worker")}
        </DButton>
      </div>
      <p className="text-xs text-zinc-500">{tr("Both actions ask for confirmation. Stopping marks a running job as interrupted.")}</p>
      {result && !result.cancelled ? (
        <Notice tone={result.ok ? "ok" : "bad"}>{result.ok ? tr("Done.") : `Failed: ${result.error}`}</Notice>
      ) : null}
    </div>
  );
}

export default function SettingsPage() {
  const me = useMe();
  const status = useDesktopStatus();
  const scheduler = useScheduler();
  const app = useAppInfo();
  const host = useHost();
  const stack = useStack();
  const sync = scheduler.data?.find((k) => k.kind === SYNC_KIND);
  const isAdmin = can(me.data, "system:manage");

  function exportDiagnostics() {
    // Only values already sanitized for display: no secrets, URLs or learner data.
    const report = {
      generated_at: new Date().toISOString(),
      app: app.data ?? null,
      status: status.data ?? null,
      scheduler: scheduler.data ?? null,
      stack: stack.data ?? null,
      host: host.data ?? null,
      user_agent: navigator.userAgent,
    };
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `eduintelligence-diagnostics-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <>
      <PageHeader title={tr("Settings")} />
      <div className="grid grid-cols-12 gap-4">
        <Panel title={tr("Desktop app")} icon={<Monitor className="size-3.5" />} className="col-span-12 lg:col-span-6">
          <AppSettings />
        </Panel>

        <Panel title={tr("Background services")} icon={<Boxes className="size-3.5" />} className="col-span-12 lg:col-span-6">
          <BackgroundServices />
        </Panel>

        <Panel title={tr("Synchronization")} icon={<RefreshCw className="size-3.5" />} className="col-span-12 lg:col-span-6">
          <QueryState isPending={scheduler.isPending} error={scheduler.error} />
          {sync ? (
            <div className="space-y-3">
              <KeyValues
                rows={[
                  ["Scheduler", sync.enabled ? (sync.paused ? "paused" : "enabled") : "disabled"],
                  ["Interval", `${sync.interval_hours} hours`],
                  ["Next run", sync.enabled && !sync.paused ? localTime(sync.next_run_at) : "—"],
                ]}
              />
              <Link href="/desktop/sync/" className="text-sm text-emerald-400 hover:underline">
                {isAdmin ? tr("Change schedule") : tr("View schedule")}
              </Link>
            </div>
          ) : null}
        </Panel>

        <Panel title={tr("Background worker")} icon={<Wrench className="size-3.5" />} className="col-span-12 lg:col-span-6">
          <WorkerControls />
        </Panel>

        <Panel title={tr("Databases and storage")} icon={<Server className="size-3.5" />} className="col-span-12 lg:col-span-6">
          <QueryState isPending={status.isPending} error={status.error} />
          {status.data ? (
            <KeyValues
              rows={[
                ["PostgreSQL", <StatusText key="p" tone={status.data.services.postgres.healthy ? "ok" : "bad"}>{status.data.services.postgres.healthy ? "connected" : "unreachable"}</StatusText>],
                ["ClickHouse", <StatusText key="c" tone={status.data.services.clickhouse.healthy ? "ok" : "bad"}>{status.data.services.clickhouse.healthy ? "connected" : "unreachable"}</StatusText>],
                ["Job queue (Redis)", <StatusText key="r" tone={status.data.services.redis.healthy ? "ok" : "bad"}>{status.data.services.redis.healthy ? "connected" : "unreachable"}</StatusText>],
                ["Model artifacts", `object store (${status.data.storage.object_store}), loaded on demand`],
                ["Event log retention", `${status.data.storage.event_retention_days} days`],
                ["Backups", status.data.backup.available ? `last snapshot ${localTime(status.data.backup.generated_at)}` : "no status snapshot"],
              ]}
            />
          ) : null}
        </Panel>

        <Panel title={tr("About and diagnostics")} icon={<Download className="size-3.5" />} className="col-span-12">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <KeyValues
              rows={[
                ["Desktop app", app.data ? `${app.data.version}${app.data.packaged ? "" : " (development)"}` : "browser"],
                ["Electron", app.data?.electron ?? "—"],
                ["API build", status.data?.version ?? "—"],
              ]}
            />
            <DButton onClick={exportDiagnostics} disabled={!status.data}>
              <Download className="size-3.5" /> {tr("Export diagnostics")}
            </DButton>
          </div>
          <p className="mt-3 text-xs text-zinc-500">
            {tr("The diagnostics file contains service health, schedule, job summaries and machine metrics. It contains no credentials, URLs or learner records.")}
          </p>
        </Panel>
      </div>
    </>
  );
}
