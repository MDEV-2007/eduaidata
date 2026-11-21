"use client";

import { DataStatus, Panel } from "@/components/analytics-chrome";
import { EmptyRow, Table, Td } from "@/components/ui";
import { type AssessmentRow, monthLabel, num, pct, useAnalytics, useAnalyticsFilters } from "@/lib/analytics";
import { tr } from "@/lib/i18n";

export default function AssessmentsPage() {
  const { filters } = useAnalyticsFilters();
  const assessments = useAnalytics<AssessmentRow[]>("/assessments", filters);
  const rows = assessments.data?.data ?? [];

  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Assessments")}</h1>
      <DataStatus envelope={assessments.data} exportView="assessments" />
      {assessments.data?.data ? (
        <Panel
          title={tr("Assessment comparison")}
          description={tr("Difficulty index = mean score / 100 (higher is easier). Rows of one subject compare test versions.")}
        >
          <Table head={["Assessment", "Subject", "Type", "Attempts", "Average", "Difficulty", "Spread (SD)", "Completion", "Avg. duration", "Period"]}>
            {rows.length === 0 ? <EmptyRow colSpan={10}>{tr("No assessment has enough learners in this slice.")}</EmptyRow> : null}
            {rows.map((a) => (
              <tr key={a.assessment_id}>
                <Td className="font-medium text-slate-900">{a.assessment}</Td>
                <Td>{a.subject}</Td>
                <Td>{a.assessment_type}</Td>
                <Td className="tabular-nums">{num(a.attempts, 0)}</Td>
                <Td className="tabular-nums">{num(a.average_score)}</Td>
                <Td className="tabular-nums">{a.difficulty_index ?? "—"}</Td>
                <Td className="tabular-nums">{num(a.stddev)}</Td>
                <Td className="tabular-nums">{pct(a.completion_rate)}</Td>
                <Td className="tabular-nums">{a.average_duration_s === null ? "—" : `${Math.round(a.average_duration_s / 60)} min`}</Td>
                <Td className="whitespace-nowrap">
                  {monthLabel(a.first_period)}
                  {a.last_period !== a.first_period ? ` – ${monthLabel(a.last_period)}` : ""}
                </Td>
              </tr>
            ))}
          </Table>
        </Panel>
      ) : null}
    </div>
  );
}
