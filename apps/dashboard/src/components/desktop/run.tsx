"use client";

/** Live progress of one job run (Phase 5): steps and events from GET /desktop/jobs/{id}. */
import { CheckCircle2, CircleSlash, Loader2, XCircle } from "lucide-react";
import { DTable, DTd, Notice, Pill, QueryState, runTone } from "@/components/desktop/kit";
import { useNow } from "@/lib/connection";
import {
  count,
  gateReason,
  isActive,
  localTime,
  relative,
  useJobDetail,
  type DesktopStatus,
  type RunStep,
} from "@/lib/desktop";
import { tr } from "@/lib/i18n";

/** A running job without a heartbeat for this long is probably orphaned (worker gone). */
const HEARTBEAT_STALE_MS = 3 * 60_000;

export function duration(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${s % 60}s`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

function since(start: string | null, end: string | null, now: number): string {
  if (!start) return "—";
  return duration((end ? new Date(end).getTime() : now) - new Date(start).getTime());
}

const STEP_LABEL: Record<string, string> = {
  labels: tr("Labels (subjects, levels)"),
  assessment_attempts: tr("Assessment attempts"),
  question_responses: tr("Question responses"),
  "assessment_attempts:changes": tr("Assessment attempts (changes)"),
  "question_responses:changes": tr("Question responses (changes)"),
  invalidations: tr("Invalidated records"),
  deletions: tr("Deleted learners"),
};

function StepIcon({ state }: { state: RunStep["state"] }) {
  switch (state) {
    case "running":
      return <Loader2 aria-label={tr("running")} className="size-4 animate-spin text-sky-400" />;
    case "done":
      return <CheckCircle2 aria-label={tr("done")} className="size-4 text-emerald-400" />;
    case "failed":
      return <XCircle aria-label={tr("failed")} className="size-4 text-rose-400" />;
    default:
      return <CircleSlash aria-label={tr("stopped")} className="size-4 text-zinc-500" />;
  }
}

export function RunProgress({
  runId,
  worker,
}: {
  runId: string;
  worker?: DesktopStatus["worker"]["state"];
}) {
  const detail = useJobDetail(runId);
  const active = detail.data ? isActive(detail.data.run.status) : false;
  const now = useNow(active);

  if (!detail.data) return <QueryState isPending={detail.isPending} error={detail.error} />;
  const { run, progress, events, truncated } = detail.data;
  const heartbeatAge = run.heartbeat_at ? now - new Date(run.heartbeat_at).getTime() : null;
  const gate = run.result["gate"] as { reasons?: string[] } | undefined;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-sm">
        <Pill tone={runTone(run.status)}>{run.status}</Pill>
        <span className="text-zinc-400">
          {tr("Trigger")} <span className="text-zinc-200">{run.trigger}</span>
        </span>
        <span className="text-zinc-400">
          {tr("Started")} <span className="text-zinc-200">{localTime(run.started_at ?? run.created_at)}</span>
        </span>
        <span className="text-zinc-400">
          {active ? tr("Running for") : "Took"}{" "}
          <span className="font-mono text-zinc-200">{since(run.started_at, run.finished_at, now)}</span>
        </span>
        <span className="text-zinc-400">
          {tr("Imported")} <span className="font-mono text-zinc-200">{count(progress.records)}</span> {tr("records")}
        </span>
        {run.status === "running" ? (
          <span className="text-zinc-400">
            {tr("Heartbeat")} <span className="text-zinc-200">{relative(run.heartbeat_at, now)}</span>
          </span>
        ) : null}
      </div>

      {run.status === "queued" && worker && worker !== "running" ? (
        <Notice tone="warn">
          Queued. The background worker is {worker}, so the run starts once the worker is running again.
        </Notice>
      ) : null}
      {run.status === "running" && heartbeatAge !== null && heartbeatAge > HEARTBEAT_STALE_MS ? (
        <Notice tone="warn">
          No heartbeat for {duration(heartbeatAge)}. If the worker stopped, this run is marked interrupted
          automatically within 15 minutes and the next scheduled run resumes from the last checkpoint.
        </Notice>
      ) : null}
      {run.status === "blocked" && gate?.reasons?.length ? (
        <Notice tone="warn">
          Blocked by the approval gate: {gate.reasons.map(gateReason).join(" ")}
        </Notice>
      ) : null}
      {run.error_message && run.status !== "blocked" ? <Notice tone="bad">{run.error_message}</Notice> : null}

      {progress.steps.length > 0 ? (
        <DTable head={["", "Step", "Received", "Imported", "Duplicates", "Rejected", "Batches", "Duration", "Error"]}>
          {progress.steps.map((step) => (
            <tr key={step.step}>
              <DTd className="w-6">
                <StepIcon state={step.state} />
              </DTd>
              <DTd>
                {STEP_LABEL[step.step] ?? step.step}
                {step.state === "stopped" ? <span className="ml-2 text-xs text-zinc-500">{tr("stopped")}</span> : null}
              </DTd>
              <DTd className="font-mono tabular-nums">{step.state === "running" ? "…" : count(step.received)}</DTd>
              <DTd className="font-mono tabular-nums">{count(step.records)}</DTd>
              <DTd className={`font-mono tabular-nums ${step.duplicates ? "text-amber-300" : ""}`}>{count(step.duplicates)}</DTd>
              <DTd className={`font-mono tabular-nums ${step.rejected ? "text-rose-300" : ""}`}>{count(step.rejected)}</DTd>
              <DTd className="font-mono tabular-nums">{count(step.batches)}</DTd>
              <DTd className="font-mono">{since(step.started_at, step.finished_at, now)}</DTd>
              <DTd className="max-w-md break-words text-rose-300">{step.error ?? ""}</DTd>
            </tr>
          ))}
        </DTable>
      ) : active ? (
        <p className="text-sm text-zinc-500">
          {run.status === "queued" ? tr("Waiting for the worker to pick up the run…") : tr("Waiting for the first step…")}
        </p>
      ) : null}

      <details className="text-sm">
        <summary className="cursor-pointer text-zinc-400 hover:text-zinc-200">
          Events ({events.length}
          {truncated ? ", newest only" : ""})
        </summary>
        <ul className="mt-2 max-h-64 space-y-1 overflow-y-auto font-mono text-xs">
          {events.map((e) => (
            <li key={e.id} className="flex gap-3">
              <span className="shrink-0 text-zinc-500">{localTime(e.ts)}</span>
              <span className={e.level === "error" ? "text-rose-300" : e.level === "warning" ? "text-amber-300" : "text-zinc-300"}>
                {e.event}
              </span>
              <span className="truncate text-zinc-500">
                {typeof e.details["step"] === "string" ? e.details["step"] : ""}
              </span>
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}
