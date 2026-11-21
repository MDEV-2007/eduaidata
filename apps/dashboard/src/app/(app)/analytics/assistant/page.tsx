"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Panel } from "@/components/analytics-chrome";
import { Columns, TrendLine } from "@/components/charts";
import { Alert, Badge, Button, SyntheticBadge, Table, Td } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { useAnalyticsFilters } from "@/lib/analytics";
import type { AskResponse, Capability, Cell, ChartSpec, Fact, FactKind } from "@/lib/assistant";
import { tr } from "@/lib/i18n";

const KIND_TONE: Record<FactKind, "success" | "warning" | "neutral"> = {
  measured: "success",
  estimate: "warning",
  prediction: "neutral",
};

interface Turn {
  id: number;
  question: string;
  response: AskResponse;
}

const percent = (v: number) => `${(v * 100).toFixed(Math.abs(v) < 0.001 && v !== 0 ? 2 : 1)}%`;
const plain = (v: number) => v.toLocaleString("en-US", { maximumFractionDigits: 3 });
/** Shares (0-1) are shown as percentages; the unit comes from the semantic registry. */
const isShareUnit = (unit: string) => unit.startsWith("share");
const isShareColumn = (column: string) => /rate|improvement|gap/.test(column);

function formatValue(fact: Fact): string {
  const { value } = fact;
  if (value === null) return "—";
  if (Array.isArray(value)) return value.join(" – ");
  if (typeof value === "number") return isShareUnit(fact.unit) ? percent(value) : plain(value);
  return value;
}

function formatCell(cell: Cell, column: string): string {
  if (cell === null) return "—";
  if (typeof cell === "number") return isShareColumn(column) ? percent(cell) : plain(cell);
  return cell;
}

function AnswerChart({ chart }: { chart: ChartSpec }) {
  const first = chart.series[0];
  const points = chart.x.map((label, i) => ({ label, value: first?.data[i] ?? null }));
  const isShare = points.every((p) => p.value === null || Math.abs(p.value) <= 1);
  const format = (v: number) => (isShare ? `${(v * 100).toFixed(1)}%` : v.toFixed(1));
  return chart.type === "line" ? (
    <TrendLine ariaLabel={first?.name ?? "trend"} format={format} points={points} />
  ) : (
    <Columns horizontal ariaLabel={first?.name ?? "comparison"} format={format} points={points} height={points.length > 8 ? "h-[24rem]" : "h-56"} />
  );
}

function AnswerView({ turn }: { turn: Turn }) {
  const { response } = turn;
  const answer = response.answer;
  return (
    <div className="space-y-3 rounded-lg border border-slate-200 bg-white px-5 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <p className="font-medium text-slate-900">{turn.question}</p>
        <Badge>{response.question_intent.replace(/_/g, " ")}</Badge>
        {response.synthetic ? <SyntheticBadge /> : null}
      </div>
      {!answer ? (
        <p className="text-sm text-slate-600">{response.message}</p>
      ) : (
        <>
          <p className={answer.answered ? "text-sm leading-relaxed text-slate-800" : "text-sm text-slate-600"}>
            {answer.summary}
          </p>
          {answer.explanation ? (
            <p className="rounded-md bg-slate-50 px-3 py-2 text-sm text-slate-700">
              <span className="mr-1 text-xs font-medium text-slate-500">{tr("AI explanation (checked against the figures):")}</span>
              {answer.explanation}
            </p>
          ) : null}
          {answer.facts.length ? (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {answer.facts.map((f, i) => (
                <div key={`${f.metric}-${i}`} className="rounded-md border border-slate-200 px-3 py-2">
                  <div className="flex items-center justify-between gap-2">
                    <p className="truncate text-xs text-slate-500" title={f.label}>{f.label}</p>
                    <Badge tone={KIND_TONE[f.kind]}>{f.kind}</Badge>
                  </div>
                  <p className="mt-1 text-lg font-semibold tabular-nums text-slate-900">{formatValue(f)}</p>
                  <p className="text-[11px] text-slate-400">
                    {f.metric} · {f.unit}
                    {f.n !== null ? ` · n=${f.n.toLocaleString()}` : ""}
                  </p>
                </div>
              ))}
            </div>
          ) : null}
          {answer.chart ? <AnswerChart chart={answer.chart} /> : null}
          {answer.table ? (
            <div className="rounded-md border border-slate-200">
              <Table head={answer.table.columns}>
                {answer.table.rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((cell, j) => (
                      <Td key={j} className={typeof cell === "number" ? "tabular-nums" : undefined}>
                        {formatCell(cell, answer.table?.columns[j] ?? "")}
                      </Td>
                    ))}
                  </tr>
                ))}
              </Table>
              {answer.table.total_rows > answer.table.rows.length ? (
                <p className="px-5 py-2 text-xs text-slate-500">
                  Showing {answer.table.rows.length} of {answer.table.total_rows} rows.
                </p>
              ) : null}
            </div>
          ) : null}
          {answer.caveats.length ? (
            <ul className="space-y-1 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
              {answer.caveats.map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          ) : null}
          <details className="text-xs text-slate-500">
            <summary className="cursor-pointer">{tr("How this was computed")}</summary>
            <p className="mt-1">
              Dataset version v{response.dataset_version} · privacy threshold k={response.k_threshold} · operations:{" "}
              {response.plan?.operations.join(", ") || "none"} · metrics: {response.plan?.metrics.join(", ") || "none"}
              {response.plan && Object.keys(response.plan.filters).length
                ? ` · detected filters: ${Object.keys(response.plan.filters).join(", ")}`
                : ""}
              . No SQL was generated; numbers come from approved analytics functions.
            </p>
          </details>
        </>
      )}
    </div>
  );
}

export default function AssistantPage() {
  const { filters } = useAnalyticsFilters();
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const capabilities = useQuery({
    queryKey: ["assistant", "capabilities"],
    queryFn: () => api<Capability[]>("/assistant/capabilities"),
  });
  const ask = useMutation({
    mutationFn: (q: string) =>
      api<AskResponse>("/assistant/ask", {
        method: "POST",
        body: {
          organization_id: filters.organization_id ?? "",
          synthetic: filters.synthetic === "true",
          question: q,
          subject_id: filters.subject_id ?? null,
          topic_id: filters.topic_id ?? null,
          grade: filters.grade ? Number(filters.grade) : null,
        },
      }),
    onSuccess: (response, q) => setTurns((prev) => [{ id: Date.now(), question: q, response }, ...prev]),
  });

  const submit = (q: string) => {
    const text = q.trim();
    if (text.length >= 3 && filters.organization_id) ask.mutate(text);
  };
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit(question);
  };
  const examples = (capabilities.data ?? []).flatMap((c) => c.examples.slice(0, 1));

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">{tr("Analytics assistant")}</h1>
        <p className="mt-1 text-sm text-slate-500">
          Ask in English, Uzbek or Russian. Answers use only approved, privacy-suppressed analytics and governed metrics;
          the selected filters above apply.
        </p>
      </div>
      <Panel title={tr("Ask a question")}>
        <form onSubmit={onSubmit} className="space-y-3">
          <label htmlFor="assistant-q" className="sr-only">
            {tr("Question")}
          </label>
          <textarea
            id="assistant-q"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit(question);
              }
            }}
            maxLength={500}
            rows={2}
            placeholder={tr("e.g. Which assessment items require review?")}
            className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-emerald-500"
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" disabled={ask.isPending || question.trim().length < 3 || !filters.organization_id}>
              {ask.isPending ? tr("Analysing…") : "Ask"}
            </Button>
            {examples.map((ex) => (
              <button
                key={ex}
                type="button"
                onClick={() => {
                  setQuestion(ex);
                  submit(ex);
                }}
                className="rounded-full border border-slate-200 px-3 py-1 text-xs text-slate-600 hover:bg-slate-50"
              >
                {ex}
              </button>
            ))}
          </div>
        </form>
      </Panel>
      {ask.error ? <Alert>{ask.error instanceof ApiError ? ask.error.message: tr("Request failed")}</Alert> : null}
      {turns.map((turn) => (
        <AnswerView key={turn.id} turn={turn} />
      ))}
    </div>
  );
}
