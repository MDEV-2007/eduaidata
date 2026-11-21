"use client";

import { DataStatus, Panel } from "@/components/analytics-chrome";
import { Columns } from "@/components/charts";
import { Badge, EmptyRow, Table, Td } from "@/components/ui";
import { type TopicRow, pct, num, useAnalytics, useAnalyticsFilters } from "@/lib/analytics";
import { tr } from "@/lib/i18n";

const STRENGTH_TONE = { strong: "success", weak: "danger", typical: "neutral" } as const;

export default function TopicsPage() {
  const { filters } = useAnalyticsFilters();
  const topics = useAnalytics<TopicRow[]>("/topics", filters);
  const rows = topics.data?.data ?? [];

  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Topics")}</h1>
      <DataStatus envelope={topics.data} exportView="topics" />
      {topics.data?.data ? (
        <>
          <Panel
            title={tr("Correct rate by topic")}
            description={tr("Weakest first. Strong / weak = at least 5 points above / below the mean topic rate.")}
          >
            <Columns
              horizontal
              height={rows.length > 8 ? "h-[28rem]" : "h-64"}
              ariaLabel={tr("Correct rate by topic")}
              format={(v) => `${(v * 100).toFixed(0)}%`}
              points={rows.map((t) => ({ label: `${t.topic} · ${t.subject}`, value: t.correct_rate }))}
            />
          </Panel>
          <Panel title={tr("Topic table")} description={tr("Common mistakes = questions with the highest incorrect rate in the topic.")}>
            <Table head={["Topic", "Subject", "Responses", "Correct", "Completion", "Strength", "Common mistakes"]}>
              {rows.length === 0 ? <EmptyRow colSpan={7}>{tr("No topic has enough learners in this slice.")}</EmptyRow> : null}
              {rows.map((t) => (
                <tr key={`${t.subject_id}-${t.topic_id}`}>
                  <Td className="font-medium text-slate-900">{t.topic}</Td>
                  <Td>{t.subject}</Td>
                  <Td className="tabular-nums">{num(t.responses, 0)}</Td>
                  <Td className="tabular-nums">{pct(t.correct_rate)}</Td>
                  <Td className="tabular-nums">{pct(t.completion_rate)}</Td>
                  <Td>
                    <Badge tone={STRENGTH_TONE[t.strength]}>{t.strength}</Badge>
                  </Td>
                  <Td className="text-xs">
                    {t.common_mistakes.map((m) => `${m.question} (${pct(m.incorrect_rate, 0)} wrong)`).join(", ") || "—"}
                  </Td>
                </tr>
              ))}
            </Table>
          </Panel>
        </>
      ) : null}
    </div>
  );
}
