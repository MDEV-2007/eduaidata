"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouteId } from "@/lib/routes";
import { useState, type FormEvent } from "react";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Input, Label, Select, SyntheticBadge, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { type Calibration, type ModelVersion, MODEL_TASK_LABEL, statusTone } from "@/lib/ml";
import { can, formatDate, useMe } from "@/lib/session";
import { tr } from "@/lib/i18n";

type Metrics = Record<string, number>;
interface BiasRow {
  group: string;
  n: number;
  mae: number;
  flag: boolean;
}

function MetricsTable({ evaluation, metrics }: { evaluation: Record<string, unknown>; metrics: Metrics }) {
  const candidates = (evaluation.candidates ?? {}) as Record<string, Metrics>;
  const baseline = (evaluation.baseline ?? {}) as Metrics & { method?: string };
  const rows: [string, Metrics][] = [["baseline (prior mean)", baseline], ...Object.entries(candidates)];
  return (
    <Table head={["Model", "MAE", "RMSE", "R²"]}>
      {rows.map(([name, m]) => (
        <tr key={name}>
          <Td className="font-mono text-xs">
            {name}
            {m.rmse === metrics.rmse ? " (selected)" : ""}
          </Td>
          <Td className="tabular-nums">{m.mae ?? "—"}</Td>
          <Td className="tabular-nums">{m.rmse ?? "—"}</Td>
          <Td className="tabular-nums">{m.r2 ?? "—"}</Td>
        </tr>
      ))}
    </Table>
  );
}

function BiasTable({ bias }: { bias: Record<string, BiasRow[] | boolean> }) {
  const groups = Object.entries(bias).filter(([, v]) => Array.isArray(v)) as [string, BiasRow[]][];
  return (
    <Table head={["Dimension", "Group", "Test rows", "MAE", "Flag"]}>
      {groups.flatMap(([dimension, rows]) =>
        rows.map((r) => (
          <tr key={`${dimension}-${r.group}`}>
            <Td>{dimension.replace("_", " ")}</Td>
            <Td>{r.group}</Td>
            <Td className="tabular-nums">{r.n}</Td>
            <Td className="tabular-nums">{r.mae}</Td>
            <Td>{r.flag ? <Badge tone="danger">{tr("disparity")}</Badge> : "—"}</Td>
          </tr>
        )),
      )}
    </Table>
  );
}

function PredictForm({ model }: { model: ModelVersion }) {
  const [form, setForm] = useState({
    subject_id: "",
    grade_level: "10",
    assessment_type: "mock",
    prior_attempts: "3",
    prior_mean_score: "60",
    last_score: "65",
    days_since_last: "20",
    prior_completion_rate: "0.95",
  });
  const subjects = useQuery({
    queryKey: ["analytics-filters", model.organization_id, model.is_synthetic],
    queryFn: () =>
      api<{ data: { subjects: { id: string; label: string }[] } | null }>("/analytics/filters", {
        query: { organization_id: model.organization_id, synthetic: String(model.is_synthetic) },
      }),
  });
  const predict = useMutation({
    mutationFn: () =>
      api<{ predicted_score: number; interval_80: [number, number] | null; purpose_limit: string }>(
        `/ml/versions/${model.id}/predict`,
        {
          method: "POST",
          body: {
            ...form,
            grade_level: Number(form.grade_level),
            prior_attempts: Number(form.prior_attempts),
            prior_mean_score: Number(form.prior_mean_score),
            last_score: Number(form.last_score),
            days_since_last: Number(form.days_since_last),
            prior_completion_rate: Number(form.prior_completion_rate),
          },
        },
      ),
  });
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const fields: [keyof typeof form, string][] = [
    ["grade_level", "Grade"],
    ["prior_attempts", "Earlier attempts"],
    ["prior_mean_score", "Earlier mean score"],
    ["last_score", "Last score"],
    ["days_since_last", "Days since last"],
    ["prior_completion_rate", "Earlier completion (0–1)"],
  ];

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    predict.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="space-y-3">
      <p className="text-xs text-slate-500">
        What-if scoring of a hypothetical profile. There is no learner lookup; results are for planning, never for decisions about a person.
      </p>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <div>
          <Label htmlFor="p-subject">{tr("Subject")}</Label>
          <Select id="p-subject" value={form.subject_id} onChange={set("subject_id")} required>
            <option value="">{tr("Select…")}</option>
            {subjects.data?.data?.subjects.map((s) => (
              <option key={s.id} value={s.id}>
                {s.label}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <Label htmlFor="p-type">{tr("Assessment type")}</Label>
          <Select id="p-type" value={form.assessment_type} onChange={set("assessment_type")}>
            {["practice", "mock", "exam", "diagnostic", "other"].map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </Select>
        </div>
        {fields.map(([key, label]) => (
          <div key={key}>
            <Label htmlFor={`p-${key}`}>{label}</Label>
            <Input id={`p-${key}`} inputMode="decimal" value={form[key]} onChange={set(key)} required />
          </div>
        ))}
      </div>
      <Button type="submit" disabled={predict.isPending || !form.subject_id}>
        {tr("Predict")}
      </Button>
      {predict.data ? (
        <p className="text-sm text-slate-700">
          {tr("Predicted score")} <strong className="text-slate-900">{predict.data.predicted_score}</strong>
          {predict.data.interval_80 ? ` (80% range ${predict.data.interval_80[0]}–${predict.data.interval_80[1]})` : ""}
        </p>
      ) : null}
      {predict.error ? <Alert>{(predict.error as ApiError).message}</Alert> : null}
    </form>
  );
}

export default function ModelDetailPage() {
  const id = useRouteId();
  const { data: me } = useMe();
  const queryClient = useQueryClient();
  const key = ["ml-version", id];
  const model = useQuery({
    queryKey: key,
    queryFn: () => api<ModelVersion>(`/ml/versions/${id}`),
    refetchInterval: (q) => (q.state.data && ["queued", "training"].includes(q.state.data.training_status) ? 2000 : false),
  });
  const m = model.data;
  const calibrations = useQuery({
    queryKey: ["ml-calibrations", id],
    queryFn: () => api<Calibration[]>(`/ml/versions/${id}/calibrations`),
    enabled: m?.task === "question_calibration" && m.training_status === "trained",
  });
  const action = useMutation({
    mutationFn: (kind: "approve" | "reject" | "deploy") => api<ModelVersion>(`/ml/versions/${id}/${kind}`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: key }),
  });

  if (model.error) return <Alert>{(model.error as ApiError).message}</Alert>;
  if (!m) return <p className="text-sm text-slate-500">{tr("Loading…")}</p>;
  const evaluation = m.evaluation;
  const canApprove = can(me, "model:approve");

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <Link href="/ml" className="text-sm text-slate-500 hover:underline">
          {tr("← AI models")}
        </Link>
        <h1 className="text-xl font-semibold text-slate-900">
          {MODEL_TASK_LABEL[m.task]} v{m.version}
        </h1>
        {m.is_synthetic ? <SyntheticBadge /> : null}
        <Badge tone={statusTone(m.training_status)}>{m.training_status.replace("_", " ")}</Badge>
        <Badge tone={statusTone(m.approval_status)}>{m.approval_status.replace("_", " ")}</Badge>
        <Badge tone={statusTone(m.deployment_status)}>{m.deployment_status.replace("_", " ")}</Badge>
      </div>

      <Card>
        <CardHeader
          title={tr("Version")}
          action={
            canApprove ? (
              <span className="flex gap-2">
                {m.approval_status === "pending_review" ? (
                  <>
                    <Button variant="secondary" onClick={() => action.mutate("approve")}>
                      {tr("Approve")}
                    </Button>
                    <Button variant="ghost" onClick={() => action.mutate("reject")}>
                      {tr("Reject")}
                    </Button>
                  </>
                ) : null}
                {m.approval_status === "approved" && m.deployment_status !== "deployed" ? (
                  <Button onClick={() => action.mutate("deploy")}>{tr("Deploy")}</Button>
                ) : null}
              </span>
            ) : null
          }
        />
        <dl className="grid grid-cols-2 gap-4 px-5 py-4 text-sm md:grid-cols-4">
          {[
            ["Algorithm", m.algorithm ?? "—"],
            ["Trained", formatDate(m.finished_at)],
            ["Reviewed", formatDate(m.reviewed_at)],
            ["Deployed", formatDate(m.deployed_at)],
            ["Code version", m.code_version],
            ["Artifact SHA-256", m.artifact_sha256 ? `${m.artifact_sha256.slice(0, 12)}…` : "—"],
            ["Training data versions", String(m.training_dataset_version_ids.length)],
            ["Sample", evaluation.sample_permille ? `${Number(evaluation.sample_permille) / 10}% of learners` : "—"],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-slate-500">{label}</dt>
              <dd className="break-all text-slate-900">{value}</dd>
            </div>
          ))}
        </dl>
        {m.error_message ? (
          <div className="px-5 pb-4">
            <Alert>{m.error_message}</Alert>
          </div>
        ) : null}
        {action.error ? (
          <div className="px-5 pb-4">
            <Alert>{(action.error as ApiError).message}</Alert>
          </div>
        ) : null}
      </Card>

      {m.task === "performance_prediction" && m.training_status === "trained" ? (
        <>
          <Card>
            <CardHeader
              title={tr("Evaluation on the held-out month")}
              description={`Temporal split: test month ${String((evaluation.split as { test_month?: string } | undefined)?.test_month ?? "—")}. ${evaluation.beats_baseline ? tr("Beats the baseline.") : tr("Does NOT beat the baseline.")}`}
            />
            <MetricsTable evaluation={evaluation} metrics={m.metrics} />
          </Card>
          <Card>
            <CardHeader title={tr("Subgroup error (bias check)")} description={tr("Groups with MAE above 1.25 × overall are flagged and block approval.")} />
            <BiasTable bias={(evaluation.bias ?? {}) as Record<string, BiasRow[] | boolean>} />
          </Card>
          <Card>
            <CardHeader title={tr("Leakage checks")} />
            <pre className="overflow-x-auto px-5 py-4 text-xs text-slate-700">{JSON.stringify(evaluation.leakage_checks, null, 2)}</pre>
          </Card>
          {m.deployment_status === "deployed" ? (
            <Card>
              <CardHeader title={tr("Scenario prediction")} />
              <div className="px-5 py-4">
                <PredictForm model={m} />
              </div>
            </Card>
          ) : null}
        </>
      ) : null}

      {m.task === "question_calibration" && m.training_status === "trained" ? (
        <>
          <Card>
            <CardHeader title={tr("Calibration by subject")} description={tr("EAP reliability; items with infit/outfit outside 0.7–1.3 are misfits.")} />
            <Table head={["Subject", "Status", "Attempts", "Items", "Reliability", "Misfit items", "Converged"]}>
              {Object.entries((evaluation.subjects ?? {}) as Record<string, Record<string, unknown>>).map(([subject, s]) => (
                <tr key={subject}>
                  <Td className="font-mono text-xs">{subject.slice(0, 8)}</Td>
                  <Td>{String(s.status)}</Td>
                  <Td className="tabular-nums">{String(s.attempts ?? "—")}</Td>
                  <Td className="tabular-nums">{String(s.items ?? "—")}</Td>
                  <Td className="tabular-nums">{String(s.reliability ?? "—")}</Td>
                  <Td className="tabular-nums">{String(s.misfit_items ?? "—")}</Td>
                  <Td>{s.converged === undefined ? "—" : s.converged ? "yes" : "no"}</Td>
                </tr>
              ))}
            </Table>
          </Card>
          <Card>
            <CardHeader title={tr("Item parameters")} description={tr("Difficulty b on the logit scale (higher = harder). Item names appear in Analytics → Questions.")} />
            <Table head={["Question", "Difficulty", "SE", "Infit", "Outfit", "Responses"]}>
              {calibrations.data?.length === 0 ? <EmptyRow colSpan={6}>{tr("No items.")}</EmptyRow> : null}
              {calibrations.data?.slice(0, 60).map((c) => (
                <tr key={c.question_id}>
                  <Td className="font-mono text-xs">{c.question_id.slice(0, 8)}</Td>
                  <Td className="tabular-nums">{c.difficulty.toFixed(2)}</Td>
                  <Td className="tabular-nums">{c.standard_error.toFixed(3)}</Td>
                  <Td className="tabular-nums">{c.infit.toFixed(2)}</Td>
                  <Td className="tabular-nums">{c.outfit.toFixed(2)}</Td>
                  <Td className="tabular-nums">{c.responses}</Td>
                </tr>
              ))}
            </Table>
          </Card>
        </>
      ) : null}
    </div>
  );
}
