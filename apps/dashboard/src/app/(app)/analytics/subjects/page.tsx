"use client";

import Link from "next/link";
import { detailHref } from "@/lib/routes";
import { DataStatus, Panel } from "@/components/analytics-chrome";
import { Columns } from "@/components/charts";
import { EmptyRow, Table, Td } from "@/components/ui";
import { type SubjectRow, num, pct, useAnalytics, useAnalyticsFilters } from "@/lib/analytics";
import { tr } from "@/lib/i18n";

export default function SubjectsPage() {
  const { filters, query } = useAnalyticsFilters();
  const subjects = useAnalytics<SubjectRow[]>("/subjects", filters);
  const rows = subjects.data?.data ?? [];

  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Subjects")}</h1>
      <DataStatus envelope={subjects.data} exportView="subjects" />
      {subjects.data?.data ? (
        <>
          <Panel title={tr("Average score by subject")}>
            <Columns
              horizontal
              height={rows.length > 6 ? "h-80" : "h-48"}
              ariaLabel={tr("Average score by subject")}
              format={(v) => v.toFixed(1)}
              points={rows.map((s) => ({ label: s.subject, value: s.average_score }))}
            />
          </Panel>
          <Panel title={tr("Subject table")}>
            <Table head={["Subject", "Attempts", "Average", "Median (approx.)", "Completion", "Change vs previous month", "Months"]}>
              {rows.length === 0 ? <EmptyRow colSpan={7}>{tr("No subject has enough learners in this slice.")}</EmptyRow> : null}
              {rows.map((s) => (
                <tr key={s.subject_id}>
                  <Td>
                    <Link className="font-medium text-emerald-700 hover:underline" href={detailHref("/analytics/subjects", s.subject_id, query)}>
                      {s.subject}
                    </Link>
                  </Td>
                  <Td className="tabular-nums">{num(s.attempts, 0)}</Td>
                  <Td className="tabular-nums">{num(s.average_score)}</Td>
                  <Td className="tabular-nums">{num(s.median_score_approx)}</Td>
                  <Td className="tabular-nums">{pct(s.completion_rate)}</Td>
                  <Td className="tabular-nums">
                    {s.improvement_last_period === null ? "—" : `${s.improvement_last_period > 0 ? "+" : ""}${pct(s.improvement_last_period)}`}
                  </Td>
                  <Td className="tabular-nums">{s.periods}</Td>
                </tr>
              ))}
            </Table>
          </Panel>
        </>
      ) : null}
    </div>
  );
}
