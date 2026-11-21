"use client";

import { Columns, TrendLine } from "@/components/charts";
import { DataStatus, Panel } from "@/components/analytics-chrome";
import { Table, Td } from "@/components/ui";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import {
  type Activity,
  type DataStatusInfo,
  type Overview,
  type Trends,
  monthLabel,
  num,
  pct,
  useAnalytics,
  useAnalyticsFilters,
} from "@/lib/analytics";
import { formatDate } from "@/lib/session";
import { tr } from "@/lib/i18n";

const BUCKETS = Array.from({ length: 10 }, (_, i) => `${i * 10}–${i === 9 ? 100 : i * 10 + 9}`);

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-4 py-3">
      <p className="text-xs text-slate-500">{label}</p>
      <p className="mt-1 text-xl font-semibold text-slate-900">{value}</p>
      {hint ? <p className="mt-0.5 text-[11px] text-slate-400">{hint}</p> : null}
    </div>
  );
}

export default function AnalyticsOverviewPage() {
  const { filters } = useAnalyticsFilters();
  const overview = useAnalytics<Overview>("/overview", filters);
  const trends = useAnalytics<Trends>("/trends", filters);
  const activity = useQuery({
    queryKey: ["analytics", "/activity", filters],
    queryFn: () => api<Activity>("/analytics/activity", { query: { ...filters } }),
    enabled: !!filters.organization_id,
  });
  const status = useQuery({
    queryKey: ["analytics", "/data-status", filters],
    queryFn: () => api<DataStatusInfo>("/analytics/data-status", { query: { ...filters } }),
    enabled: !!filters.organization_id,
  });
  const o = overview.data?.data;
  const a = activity.data;
  const t = trends.data?.data;

  return (
    <div className="space-y-5" style={{ opacity: overview.isPlaceholderData ? 0.6 : 1 }}>
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold text-slate-900">{tr("Education overview")}</h1>
      </div>
      <DataStatus envelope={overview.data} />
      {o ? (
        <>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-4">
            <div className="rounded-lg border border-slate-200 bg-white px-5 py-4 lg:row-span-2">
              <p className="text-xs text-slate-500">{tr("Average performance")}</p>
              <p className="mt-2 text-5xl font-semibold text-slate-900">{num(o.average_score)}</p>
              <p className="mt-1 text-xs text-slate-500">
                normalized score, 0–100 · 95% CI {o.ci95 ? `${num(o.ci95[0])}–${num(o.ci95[1])}` : "—"}
              </p>
              <p className="mt-4 text-xs text-slate-500">Median (approx.)</p>
              <p className="text-lg font-semibold text-slate-900">{num(o.median_score_approx)}</p>
            </div>
            <Tile
              label={tr("Active learners")}
              value={
                !a || a.dataset_version === null || !a.available
                  ? "—"
                  : a.total?.suppressed
                    ? "suppressed"
                    : num(a.total?.learners ?? null, 0)
              }
              hint={
                a?.available === false
                  ? "unavailable for this build (rebuild adds it)"
                  : a?.total?.suppressed
                    ? "fewer than k learners"
                    : "distinct learners, all subjects"
              }
            />
            <Tile label={tr("Assessment attempts")} value={num(o.attempts, 0)} hint={`${num(o.assessments, 0)} assessments`} />
            <Tile label={tr("Completion rate")} value={pct(o.completion_rate)} hint={tr("answered / presented questions")} />
            <Tile label={tr("Subjects covered")} value={num(o.subjects_covered, 0)} hint={`${num(o.topics_analyzed, 0)} topics analyzed`} />
            <Tile label={tr("Processed records")} value={num(o.processed_records, 0)} hint={tr("accepted rows, all imports")} />
            <Tile label={tr("Data quality score")} value={o.data_quality_score === null ? "—" : `${num(o.data_quality_score)}%`} hint={tr("accepted / received rows")} />
            <Tile
              label={tr("Data freshness")}
              value={formatDate(o.last_import_at)}
              hint={o.newer_version_pending_review ? tr("A newer build awaits review") : tr("Latest successful import")}
            />
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Panel title={tr("Average score by month")} description={tr("Months with at least one non-suppressed cell. Needs 3 or more months.")}>
              {t && t.sufficient_history ? (
                <TrendLine
                  ariaLabel={tr("Average score by month")}
                  yMax={100}
                  format={(v) => v.toFixed(1)}
                  points={t.points.map((p) => ({ label: monthLabel(p.period), value: p.average_score }))}
                />
              ) : (
                <p className="text-sm text-slate-500">
                  Not enough history for a trend yet ({t?.min_periods ?? 3} months with data are required).
                </p>
              )}
            </Panel>
            <Panel title={tr("Score distribution")} description={tr("Attempts per 10-point score band.")}>
              <Columns
                ariaLabel={tr("Attempts per score band")}
                format={(v) => v.toLocaleString()}
                points={BUCKETS.map((label, i) => ({ label, value: o.score_distribution?.[i] ?? 0 }))}
              />
            </Panel>
          </div>

          {t && t.sufficient_history ? (
            <Panel title={tr("Monthly figures")} description={tr("Table view of the trend.")}>
              <Table head={["Month", "Attempts", "Average", "95% CI", "Completion"]}>
                {t.points.map((p) => (
                  <tr key={p.period}>
                    <Td>{monthLabel(p.period)}</Td>
                    <Td className="tabular-nums">{num(p.attempts, 0)}</Td>
                    <Td className="tabular-nums">{num(p.average_score)}</Td>
                    <Td className="tabular-nums">{p.ci95 ? `${num(p.ci95[0])}–${num(p.ci95[1])}` : "—"}</Td>
                    <Td className="tabular-nums">{pct(p.completion_rate)}</Td>
                  </tr>
                ))}
              </Table>
            </Panel>
          ) : null}
        </>
      ) : null}
      {status.data ? <SourcesPanel s={status.data} /> : null}
    </div>
  );
}

function SourcesPanel({ s }: { s: DataStatusInfo }) {
  const cells = Object.entries(s.gold_cells);
  return (
    <Panel
      title={tr("Data status")}
      description={tr("Synchronization, import counts and privacy suppression. Shown even before a version is approved.")}
    >
      {s.sources.length ? (
        <Table head={["Source", tr("Last successful sync"), "Last import", "Imports", "Failed", "Accepted", "Rejected", "Quality"]}>
          {s.sources.map((src) => (
            <tr key={src.name}>
              <Td>{src.name}</Td>
              <Td className="whitespace-nowrap">{src.last_successful_sync_at ? formatDate(src.last_successful_sync_at) : "never"}</Td>
              <Td className="whitespace-nowrap">{src.last_import_at ? formatDate(src.last_import_at) : "—"}</Td>
              <Td className="tabular-nums">{src.import_jobs.toLocaleString()}</Td>
              <Td className="tabular-nums">{src.failed_jobs.toLocaleString()}</Td>
              <Td className="tabular-nums">{src.accepted_rows.toLocaleString()}</Td>
              <Td className="tabular-nums">{src.rejected_rows.toLocaleString()}</Td>
              <Td>{src.quality ?? "—"}</Td>
            </tr>
          ))}
        </Table>
      ) : (
        <p className="text-sm text-slate-500">{tr("No data source for this organization and data kind.")}</p>
      )}
      <p className="mt-3 text-sm text-slate-600">
        {s.published_version === null
          ? tr("No approved analytics version yet.")
          : `Published v${s.published_version}, built ${formatDate(s.gold_built_at)}. `}
        {cells.length
          ? `Suppressed cells: ${cells.map(([t, c]) => `${t} ${c.suppressed}/${c.cells}`).join(", ")}.`
          : ""}
      </p>
    </Panel>
  );
}
