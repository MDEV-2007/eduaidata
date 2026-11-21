"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { FileText, Search } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { DButton, DTable, DTd, PageHeader, Panel, Pill, QueryState, type Tone } from "@/components/desktop/kit";
import { api } from "@/lib/api";
import { POLL_MS, type JobEvent } from "@/lib/desktop";
import { tr } from "@/lib/i18n";

const LEVEL_TONE: Record<JobEvent["level"], Tone> = {
  debug: "idle",
  info: "info",
  warning: "warn",
  error: "bad",
};
const PAGE = 100;

function timestamp(value: string): string {
  return new Intl.DateTimeFormat(undefined, {
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date(value));
}

export default function LogsPage() {
  const params = useSearchParams();
  const [level, setLevel] = useState("");
  const [component, setComponent] = useState(params.get("component") ?? "");
  const [runId, setRunId] = useState(params.get("run") ?? "");
  const [q, setQ] = useState("");
  const [expanded, setExpanded] = useState<number | null>(null);

  const events = useInfiniteQuery({
    queryKey: ["desktop", "events", level, component, runId, q],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      api<{ items: JobEvent[]; next_before_id: number | null }>("/desktop/events", {
        query: {
          level: level || undefined,
          component: component || undefined,
          run_id: /^[0-9a-f-]{36}$/i.test(runId) ? runId : undefined,
          q: q || undefined,
          before_id: pageParam,
          limit: PAGE,
        },
      }),
    getNextPageParam: (last) => last.next_before_id ?? undefined,
    refetchInterval: POLL_MS,
  });
  const rows = events.data?.pages.flatMap((p) => p.items) ?? [];
  const field =
    "h-8 rounded-md border border-white/10 bg-zinc-900 px-2 text-sm text-zinc-200 placeholder:text-zinc-600";

  return (
    <>
      <PageHeader
        title={tr("Logs")}
        subtitle={tr("Structured worker and job events. Details are redacted before they are stored; retention follows Settings.")}
      />
      <Panel title={tr("Events")} icon={<FileText className="size-3.5" />}>
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <select className={field} value={level} onChange={(e) => setLevel(e.target.value)} aria-label={tr("Severity")}>
            <option value="">{tr("All severities")}</option>
            <option value="error">{tr("Error")}</option>
            <option value="warning">{tr("Warning")}</option>
            <option value="info">{tr("Info")}</option>
            <option value="debug">{tr("Debug")}</option>
          </select>
          <input
            className={field}
            placeholder={tr("Component (e.g. worker)")}
            value={component}
            maxLength={40}
            onChange={(e) => setComponent(e.target.value.trim())}
          />
          <input
            className={`${field} w-72 font-mono text-xs`}
            placeholder={tr("Job ID")}
            value={runId}
            onChange={(e) => setRunId(e.target.value.trim())}
          />
          <label className="relative">
            <Search className="pointer-events-none absolute left-2 top-2 size-4 text-zinc-600" />
            <input
              className={`${field} pl-8`}
              placeholder={tr("Search event name")}
              value={q}
              maxLength={80}
              onChange={(e) => setQ(e.target.value)}
            />
          </label>
        </div>
        <QueryState isPending={events.isPending} error={events.error} />
        {events.data ? (
          <DTable
            head={["Time", "Severity", "Component", "Event", "Job"]}
            empty={rows.length === 0 ? tr("No events match these filters.") : undefined}
          >
            {rows.map((e) => (
              <tr
                key={e.id}
                className="cursor-pointer hover:bg-white/[0.02]"
                onClick={() => setExpanded(expanded === e.id ? null : e.id)}
              >
                <DTd className="whitespace-nowrap font-mono text-xs text-zinc-400">{timestamp(e.ts)}</DTd>
                <DTd>
                  <Pill tone={LEVEL_TONE[e.level]}>{e.level}</Pill>
                </DTd>
                <DTd className="font-mono text-xs">{e.component}</DTd>
                <DTd>
                  <span className="font-mono text-xs text-zinc-200">{e.event}</span>
                  {expanded === e.id && Object.keys(e.details).length > 0 ? (
                    <pre className="mt-2 max-w-3xl overflow-x-auto whitespace-pre-wrap break-words rounded bg-black/40 p-2 text-[11px] text-zinc-400">
                      {JSON.stringify(e.details, null, 2)}
                    </pre>
                  ) : null}
                </DTd>
                <DTd className="font-mono text-[11px] text-zinc-500">
                  {e.run_id ? (
                    <button
                      type="button"
                      className="hover:text-emerald-400"
                      onClick={(ev) => {
                        ev.stopPropagation();
                        setRunId(e.run_id ?? "");
                      }}
                    >
                      {e.run_id.slice(0, 8)}
                    </button>
                  ) : (
                    ""
                  )}
                </DTd>
              </tr>
            ))}
          </DTable>
        ) : null}
        {events.hasNextPage ? (
          <div className="mt-4 flex justify-center">
            <DButton disabled={events.isFetchingNextPage} onClick={() => void events.fetchNextPage()}>
              {tr("Load older events")}
            </DButton>
          </div>
        ) : null}
      </Panel>
    </>
  );
}
