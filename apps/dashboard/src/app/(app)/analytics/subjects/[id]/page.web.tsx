"use client";

import Link from "next/link";
import { useRouteId } from "@/lib/routes";
import { DataStatus, Panel } from "@/components/analytics-chrome";
import { Columns, TrendLine } from "@/components/charts";
import { Badge, EmptyRow, Table, Td } from "@/components/ui";
import { type SubjectDetail, monthLabel, num, pct, useAnalytics, useAnalyticsFilters } from "@/lib/analytics";
import { tr } from "@/lib/i18n";

const STRENGTH_TONE = { strong: "success", weak: "danger", typical: "neutral" } as const;

export default function SubjectDetailPage() {
  const id = useRouteId();
  const { filters, query } = useAnalyticsFilters();
  const detail = useAnalytics<SubjectDetail>(`/subjects/${id}`, filters);
  const d = detail.data?.data;

  return (
    <div className="space-y-5">
      <div className="flex items-center gap-3">
        <Link href={`/analytics/subjects?${query}`} className="text-sm text-slate-500 hover:underline">
          {tr("← Subjects")}
        </Link>
        <h1 className="text-xl font-semibold text-slate-900">{d?.subject ?? "Subject"}</h1>
      </div>
      <DataStatus envelope={detail.data} />
      {d ? (
        <>
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Panel title={tr("Average score by month")} description={tr("Comparison by assessment period.")}>
              {d.by_period.length >= 2 ? (
                <TrendLine
                  ariaLabel={`${d.subject} average score by month`}
                  yMax={100}
                  format={(v) => v.toFixed(1)}
                  points={d.by_period.map((p) => ({ label: monthLabel(p.period), value: p.average_score }))}
                />
              ) : (
                <p className="text-sm text-slate-500">{tr("Fewer than two months with data.")}</p>
              )}
            </Panel>
            <Panel title={tr("Topic correct rate")} description={tr("Share of correct answers per topic.")}>
              <Columns
                horizontal
                ariaLabel={`${d.subject} correct rate by topic`}
                format={(v) => `${(v * 100).toFixed(0)}%`}
                points={d.topics.map((t) => ({ label: t.topic, value: t.correct_rate }))}
              />
            </Panel>
          </div>

          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Panel title={tr("By grade")}>
              <Table head={["Grade", "Attempts", "Average", "Completion"]}>
                {d.by_grade.map((g) => (
                  <tr key={g.grade_level}>
                    <Td>{g.grade_level}</Td>
                    <Td className="tabular-nums">{num(g.attempts, 0)}</Td>
                    <Td className="tabular-nums">{num(g.average_score)}</Td>
                    <Td className="tabular-nums">{pct(g.completion_rate)}</Td>
                  </tr>
                ))}
              </Table>
            </Panel>
            <Panel title={tr("By assessment type")}>
              <Table head={["Type", "Attempts", "Average", "Completion"]}>
                {d.by_assessment_type.map((t) => (
                  <tr key={t.assessment_type}>
                    <Td>{t.assessment_type}</Td>
                    <Td className="tabular-nums">{num(t.attempts, 0)}</Td>
                    <Td className="tabular-nums">{num(t.average_score)}</Td>
                    <Td className="tabular-nums">{pct(t.completion_rate)}</Td>
                  </tr>
                ))}
              </Table>
            </Panel>
          </div>

          <Panel title={tr("Topics")}>
            <Table head={["Topic", "Responses", "Correct", "Completion", "Strength"]}>
              {d.topics.length === 0 ? <EmptyRow colSpan={5}>{tr("No topic data.")}</EmptyRow> : null}
              {d.topics.map((t) => (
                <tr key={t.topic_id ?? "none"}>
                  <Td>{t.topic}</Td>
                  <Td className="tabular-nums">{num(t.responses, 0)}</Td>
                  <Td className="tabular-nums">{pct(t.correct_rate)}</Td>
                  <Td className="tabular-nums">{pct(t.completion_rate)}</Td>
                  <Td>
                    <Badge tone={STRENGTH_TONE[t.strength]}>{t.strength}</Badge>
                  </Td>
                </tr>
              ))}
            </Table>
          </Panel>

          <Panel title={tr("Hardest questions")} description={tr("Lowest correct rate in this subject.")}>
            <Table head={["Question", "Topic", "Responses", "Correct", "Discrimination", "Flags"]}>
              {d.hardest_questions.map((q) => (
                <tr key={q.question_id}>
                  <Td>{q.question}</Td>
                  <Td>{q.topic}</Td>
                  <Td className="tabular-nums">{num(q.responses, 0)}</Td>
                  <Td className="tabular-nums">{pct(q.correct_rate)}</Td>
                  <Td className="tabular-nums">{q.discrimination_index ?? "—"}</Td>
                  <Td>{q.flags.join(", ") || "—"}</Td>
                </tr>
              ))}
            </Table>
          </Panel>
        </>
      ) : null}
    </div>
  );
}
