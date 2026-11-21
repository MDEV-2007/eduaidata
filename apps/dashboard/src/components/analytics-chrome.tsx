"use client";

import { useQuery } from "@tanstack/react-query";
import { useEffect, type ReactNode } from "react";
import { Alert, Button, Label, Select, SyntheticBadge } from "@/components/ui";
import { api } from "@/lib/api";
import {
  type Envelope,
  type FilterOptions,
  exportHref,
  useAnalytics,
  useAnalyticsFilters,
} from "@/lib/analytics";
import type { Organization } from "@/lib/types";
import { tr } from "@/lib/i18n";

const toMonth = (iso?: string) => (iso ? iso.slice(0, 7) : "");
const fromMonth = (value: string) => (value ? `${value}-01` : "");

/** One filter row above every analytics view; state lives in the URL. */
export function FilterBar() {
  const { filters, setFilters } = useAnalyticsFilters();
  const orgs = useQuery({
    queryKey: ["organizations"],
    queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }),
  });
  useEffect(() => {
    if (!filters.organization_id && orgs.data?.length) {
      setFilters({ organization_id: orgs.data[0].id });
    }
  }, [filters.organization_id, orgs.data, setFilters]);

  const base = { organization_id: filters.organization_id, synthetic: filters.synthetic };
  const options = useAnalytics<FilterOptions>("/filters", base);
  const opts = options.data?.data;
  const topics = (opts?.topics ?? []).filter((t) => !filters.subject_id || t.subject_id === filters.subject_id);

  return (
    <div className="flex flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-white px-4 py-3">
      <div className="w-48">
        <Label htmlFor="f-org">{tr("Organization")}</Label>
        <Select id="f-org" value={filters.organization_id ?? ""} onChange={(e) => setFilters({ organization_id: e.target.value })}>
          {orgs.data?.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </Select>
      </div>
      <div className="w-32">
        <Label htmlFor="f-data">{tr("Data")}</Label>
        <Select id="f-data" value={filters.synthetic ?? "false"} onChange={(e) => setFilters({ synthetic: e.target.value === "true" ? "true" : "" })}>
          <option value="false">{tr("Real")}</option>
          <option value="true">{tr("Synthetic")}</option>
        </Select>
      </div>
      <div className="w-36">
        <Label htmlFor="f-from">{tr("From month")}</Label>
        <input
          id="f-from"
          type="month"
          className="h-9 w-full rounded-md border border-slate-300 px-2 text-sm"
          value={toMonth(filters.date_from)}
          onChange={(e) => setFilters({ date_from: fromMonth(e.target.value) })}
        />
      </div>
      <div className="w-36">
        <Label htmlFor="f-to">{tr("To month")}</Label>
        <input
          id="f-to"
          type="month"
          className="h-9 w-full rounded-md border border-slate-300 px-2 text-sm"
          value={toMonth(filters.date_to)}
          onChange={(e) => setFilters({ date_to: fromMonth(e.target.value) })}
        />
      </div>
      <div className="w-40">
        <Label htmlFor="f-subject">{tr("Subject")}</Label>
        <Select id="f-subject" value={filters.subject_id ?? ""} onChange={(e) => setFilters({ subject_id: e.target.value, topic_id: "" })}>
          <option value="">{tr("All")}</option>
          {opts?.subjects.map((s) => (
            <option key={s.id} value={s.id}>
              {s.label}
            </option>
          ))}
        </Select>
      </div>
      <div className="w-24">
        <Label htmlFor="f-grade">{tr("Grade")}</Label>
        <Select id="f-grade" value={filters.grade ?? ""} onChange={(e) => setFilters({ grade: e.target.value })}>
          <option value="">{tr("All")}</option>
          {opts?.grades.map((g) => (
            <option key={g} value={String(g)}>
              {g}
            </option>
          ))}
        </Select>
      </div>
      <div className="w-32">
        <Label htmlFor="f-type">{tr("Assessment type")}</Label>
        <Select id="f-type" value={filters.assessment_type ?? ""} onChange={(e) => setFilters({ assessment_type: e.target.value })}>
          <option value="">{tr("All")}</option>
          {opts?.assessment_types.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </Select>
      </div>
      <div className="w-40">
        <Label htmlFor="f-topic">{tr("Topic")}</Label>
        <Select id="f-topic" value={filters.topic_id ?? ""} onChange={(e) => setFilters({ topic_id: e.target.value })}>
          <option value="">{tr("All")}</option>
          {topics.map((t) => (
            <option key={t.id} value={t.id}>
              {t.label}
            </option>
          ))}
        </Select>
      </div>
      <Button
        variant="ghost"
        onClick={() =>
          setFilters({ date_from: "", date_to: "", subject_id: "", grade: "", assessment_type: "", topic_id: "" })
        }
      >
        {tr("Reset")}
      </Button>
    </div>
  );
}

/** Version, synthetic marker, suppression and ignored-filter notes for one response. */
export function DataStatus<T>({ envelope, exportView }: { envelope?: Envelope<T>; exportView?: string }) {
  const { filters } = useAnalyticsFilters();
  if (!envelope) return null;
  if (envelope.dataset_version === null) {
    return <Alert>{envelope.message ?? tr("No approved analytics version yet.")}</Alert>;
  }
  const s = envelope.suppression;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
      {envelope.synthetic ? (
        <span className="inline-flex items-center gap-2">
          <SyntheticBadge /> {tr("Synthetic data — not real learners")}
        </span>
      ) : null}
      <span>Published dataset v{envelope.dataset_version}</span>
      {s ? (
        <span>
          {s.suppressed.toLocaleString()} of {s.cells.toLocaleString()} cells suppressed (fewer than{" "}
          {envelope.k_threshold} learners) and excluded from all figures
        </span>
      ) : null}
      {envelope.ignored_filters?.length ? (
        <span className="text-amber-700">Not applicable to this view: {envelope.ignored_filters.join(", ")}</span>
      ) : null}
      {exportView ? (
        <a className="font-medium text-emerald-700 hover:underline" href={exportHref(exportView, filters)}>
          {tr("Export CSV")}
        </a>
      ) : null}
    </div>
  );
}

export function Panel({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <section className="rounded-lg border border-slate-200 bg-white">
      <header className="border-b border-slate-200 px-5 py-3">
        <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
        {description ? <p className="mt-0.5 text-xs text-slate-500">{description}</p> : null}
      </header>
      <div className="p-5">{children}</div>
    </section>
  );
}
