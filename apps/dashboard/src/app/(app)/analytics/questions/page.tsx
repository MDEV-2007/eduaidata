"use client";

import { useState } from "react";
import { DataStatus, Panel } from "@/components/analytics-chrome";
import { Badge, EmptyRow, Label, Select, Table, Td } from "@/components/ui";
import { type QuestionRow, num, pct, useAnalytics, useAnalyticsFilters } from "@/lib/analytics";
import { tr } from "@/lib/i18n";

const FLAG_LABEL: Record<string, string> = {
  too_easy: "too easy",
  too_hard: "too hard",
  low_discrimination: "low discrimination",
};

export default function QuestionsPage() {
  const { filters } = useAnalyticsFilters();
  const [order, setOrder] = useState("hardest");
  const questions = useAnalytics<QuestionRow[]>("/questions", filters, { order, limit: "300" });
  const rows = questions.data?.data ?? [];
  const flagged = rows.filter((q) => q.flags.length > 0).length;

  return (
    <div className="space-y-5">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Question intelligence")}</h1>
      <DataStatus envelope={questions.data} exportView="questions" />
      {questions.data?.data ? (
        <Panel
          title={`Questions (${rows.length}, ${flagged} flagged for review)`}
          description={tr("Discrimination: item–total correlation from 50+ responses per month. IRT difficulty (logits, higher = harder) comes from the deployed Rasch calibration.")}
        >
          <div className="mb-4 w-48">
            <Label htmlFor="q-order">{tr("Order")}</Label>
            <Select id="q-order" value={order} onChange={(e) => setOrder(e.target.value)}>
              <option value="hardest">{tr("Hardest first")}</option>
              <option value="easiest">{tr("Easiest first")}</option>
              <option value="discrimination">{tr("Lowest discrimination")}</option>
            </Select>
          </div>
          <Table head={["Question", "Subject", "Topic", "Responses", "Correct", "Unanswered", "Time (approx.)", "Discrimination", "IRT difficulty", "Flags"]}>
            {rows.length === 0 ? <EmptyRow colSpan={10}>{tr("No question has enough learners in this slice.")}</EmptyRow> : null}
            {rows.map((q) => (
              <tr key={q.question_id}>
                <Td className="font-medium text-slate-900">{q.question}</Td>
                <Td>{q.subject}</Td>
                <Td>{q.topic}</Td>
                <Td className="tabular-nums">{num(q.responses, 0)}</Td>
                <Td className="tabular-nums">{pct(q.correct_rate)}</Td>
                <Td className="tabular-nums">{pct(q.unanswered_rate)}</Td>
                <Td className="tabular-nums">
                  {q.response_time_ms_approx === null ? "—" : `${Math.round(q.response_time_ms_approx / 1000)} s`}
                </Td>
                <Td className="tabular-nums">{q.discrimination_index ?? "—"}</Td>
                <Td className="tabular-nums">
                  {q.irt_difficulty === null ? (
                    <span className="text-slate-400">{tr("uncalibrated")}</span>
                  ) : (
                    <span title={`SE ${q.irt_standard_error ?? "—"}`}>
                      {q.irt_difficulty.toFixed(2)}
                      {q.calibration_status === "misfit" ? " (misfit)" : ""}
                    </span>
                  )}
                </Td>
                <Td>
                  <span className="flex flex-wrap gap-1">
                    {q.flags.map((f) => (
                      <Badge key={f} tone="warning">
                        {FLAG_LABEL[f] ?? f}
                      </Badge>
                    ))}
                  </span>
                </Td>
              </tr>
            ))}
          </Table>
        </Panel>
      ) : null}
    </div>
  );
}
