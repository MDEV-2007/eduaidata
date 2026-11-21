"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouteId } from "@/lib/routes";
import { useState, type FormEvent } from "react";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Input, Label, Select, SyntheticBadge, Table, Td, Textarea } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import type { FilterOptions, Envelope } from "@/lib/analytics";
import type { ModelVersion } from "@/lib/ml";
import {
  ANALYSIS_TYPES,
  type Analysis,
  type AnalysisType,
  type ExportRequest,
  type ProjectDetail,
  RESPONSE_DIMENSIONS,
  SCORE_DIMENSIONS,
  formatStat,
} from "@/lib/research";
import { can, formatDate, useMe } from "@/lib/session";
import { tr } from "@/lib/i18n";

const DIMENSION_LABEL: Record<string, string> = {
  grade_level: "Grade",
  assessment_type: tr("Assessment type"),
  subject_id: "Subject",
  topic_id: "Topic",
  period: "Month",
};

function groupOptions(dimension: string, options?: FilterOptions): { value: string; label: string }[] {
  if (!options) return [];
  if (dimension === "grade_level") return options.grades.map((g) => ({ value: String(g), label: String(g) }));
  if (dimension === "assessment_type") return options.assessment_types.map((t) => ({ value: t, label: t }));
  if (dimension === "subject_id") return options.subjects.map((s) => ({ value: s.id, label: s.label }));
  if (dimension === "topic_id") return options.topics.map((t) => ({ value: t.id, label: t.label }));
  return [];
}

function AddAnalysis({ detail }: { detail: ProjectDetail }) {
  const queryClient = useQueryClient();
  const project = detail.project;
  const [title, setTitle] = useState("");
  const [type, setType] = useState<AnalysisType>("group_comparison");
  const [dimension, setDimension] = useState("grade_level");
  const [groupA, setGroupA] = useState("");
  const [groupB, setGroupB] = useState("");
  const [modelId, setModelId] = useState("");
  const options = useQuery({
    queryKey: ["analytics", "/filters", project.organization_id, project.is_synthetic],
    queryFn: () =>
      api<Envelope<FilterOptions>>("/analytics/filters", {
        query: { organization_id: project.organization_id, synthetic: String(project.is_synthetic) },
      }),
  });
  const models = useQuery({
    queryKey: ["ml-versions", project.organization_id],
    queryFn: () => api<ModelVersion[]>("/ml/versions", { query: { organization_id: project.organization_id } }),
    enabled: type === "model_evaluation",
  });
  const choices = groupOptions(dimension, options.data?.data ?? undefined);
  const dimensions = type === "proportion_comparison" ? RESPONSE_DIMENSIONS : SCORE_DIMENSIONS;
  const twoGroups = type === "group_comparison" || type === "proportion_comparison";

  const add = useMutation({
    mutationFn: () => {
      const spec: Record<string, unknown> = { type };
      if (type === "model_evaluation") spec.model_version_id = modelId;
      if (type === "anova" || twoGroups) spec.dimension = dimension;
      if (twoGroups) Object.assign(spec, { group_a: groupA, group_b: groupB });
      return api<Analysis>(`/research/projects/${project.id}/analyses`, { method: "POST", body: { title, spec } });
    },
    onSuccess: () => {
      setTitle("");
      return queryClient.invalidateQueries({ queryKey: ["research-project", project.id] });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    add.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="grid grid-cols-1 gap-3 border-b border-slate-200 px-5 py-4 md:grid-cols-4">
      <div className="md:col-span-2">
        <Label htmlFor="a-title">{tr("Title")}</Label>
        <Input id="a-title" value={title} onChange={(e) => setTitle(e.target.value)} minLength={3} required />
      </div>
      <div className="md:col-span-2">
        <Label htmlFor="a-type">{tr("Analysis")}</Label>
        <Select id="a-type" value={type} onChange={(e) => setType(e.target.value as AnalysisType)}>
          {Object.entries(ANALYSIS_TYPES).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
      </div>
      {type === "anova" || twoGroups ? (
        <div>
          <Label htmlFor="a-dim">{tr("Group by")}</Label>
          <Select id="a-dim" value={dimension} onChange={(e) => { setDimension(e.target.value); setGroupA(""); setGroupB(""); }}>
            {dimensions.map((d) => (
              <option key={d} value={d}>
                {DIMENSION_LABEL[d]}
              </option>
            ))}
          </Select>
        </div>
      ) : null}
      {twoGroups
        ? ([["a-ga", "Group A", groupA, setGroupA], ["a-gb", "Group B", groupB, setGroupB]] as const).map(([id, label, value, setter]) => (
            <div key={id}>
              <Label htmlFor={id}>{label}</Label>
              {dimension === "period" ? (
                <Input id={id} placeholder="YYYY-MM-01" value={value} onChange={(e) => setter(e.target.value)} required />
              ) : (
                <Select id={id} value={value} onChange={(e) => setter(e.target.value)} required>
                  <option value="">{tr("Select…")}</option>
                  {choices.map((c) => (
                    <option key={c.value} value={c.value}>
                      {c.label}
                    </option>
                  ))}
                </Select>
              )}
            </div>
          ))
        : null}
      {type === "model_evaluation" ? (
        <div className="md:col-span-2">
          <Label htmlFor="a-model">{tr("Model version")}</Label>
          <Select id="a-model" value={modelId} onChange={(e) => setModelId(e.target.value)} required>
            <option value="">{tr("Select…")}</option>
            {models.data
              ?.filter((m) => m.is_synthetic === project.is_synthetic && m.training_status === "trained")
              .map((m) => (
                <option key={m.id} value={m.id}>
                  {m.task} v{m.version} ({m.approval_status})
                </option>
              ))}
          </Select>
        </div>
      ) : null}
      <div className="flex items-end">
        <Button type="submit" disabled={add.isPending}>
          {add.isPending ? tr("Running…") : tr("Run analysis")}
        </Button>
      </div>
      {add.error ? (
        <div className="md:col-span-4">
          <Alert>{(add.error as ApiError).message}</Alert>
        </div>
      ) : null}
    </form>
  );
}

function AnalysisCard({ analysis, projectId }: { analysis: Analysis; projectId: string }) {
  const queryClient = useQueryClient();
  const rerun = useMutation({
    mutationFn: () => api<Analysis>(`/research/analyses/${analysis.id}/rerun`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["research-project", projectId] }),
  });
  const entries = Object.entries(analysis.result).filter(([, v]) => !(Array.isArray(v) && v.length > 0 && typeof v[0] === "object"));
  const groupMeans = analysis.result.group_means as { group: string; n: number; mean: number }[] | undefined;
  return (
    <div className="border-b border-slate-200 px-5 py-4 last:border-b-0">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-medium text-slate-900">{analysis.title}</p>
          <p className="text-xs text-slate-500">
            {String(analysis.result.test ?? analysis.spec.type)} · result {analysis.result_sha256.slice(0, 12)} · code{" "}
            {analysis.code_version} · {formatDate(analysis.created_at)}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {analysis.reproduced === null ? (
            <Badge>{tr("not re-run")}</Badge>
          ) : analysis.reproduced ? (
            <Badge tone="success">reproduced ({analysis.reruns})</Badge>
          ) : (
            <Badge tone="danger">{tr("NOT reproduced")}</Badge>
          )}
          <Button variant="secondary" onClick={() => rerun.mutate()} disabled={rerun.isPending}>
            {tr("Re-run")}
          </Button>
        </div>
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-1 text-sm md:grid-cols-4">
        {entries
          .filter(([k]) => k !== "test")
          .map(([key, value]) => (
            <div key={key} className="flex justify-between gap-2 border-b border-slate-100 py-0.5">
              <dt className="text-xs text-slate-500">{key.replace(/_/g, " ")}</dt>
              <dd className="tabular-nums text-slate-900">{formatStat(value)}</dd>
            </div>
          ))}
      </dl>
      {groupMeans ? (
        <div className="mt-3 max-w-md">
          <Table head={["Group", "n", "Mean"]}>
            {groupMeans.map((g) => (
              <tr key={g.group}>
                <Td>{g.group}</Td>
                <Td className="tabular-nums">{g.n.toLocaleString()}</Td>
                <Td className="tabular-nums">{g.mean.toFixed(2)}</Td>
              </tr>
            ))}
          </Table>
        </div>
      ) : null}
      {rerun.error ? <Alert>{(rerun.error as ApiError).message}</Alert> : null}
    </div>
  );
}

function Exports({ detail }: { detail: ProjectDetail }) {
  const queryClient = useQueryClient();
  const [table, setTable] = useState("performance_cells");
  const [format, setFormat] = useState("csv");
  const [justification, setJustification] = useState("");
  const request = useMutation({
    mutationFn: () =>
      api<ExportRequest>(`/research/projects/${detail.project.id}/exports`, {
        method: "POST",
        body: { gold_table: table, file_format: format, justification },
      }),
    onSuccess: () => {
      setJustification("");
      return queryClient.invalidateQueries({ queryKey: ["research-project", detail.project.id] });
    },
  });
  return (
    <>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          request.mutate();
        }}
        className="grid grid-cols-1 gap-3 border-b border-slate-200 px-5 py-4 md:grid-cols-4"
      >
        <div>
          <Label htmlFor="e-table">{tr("Gold table")}</Label>
          <Select id="e-table" value={table} onChange={(e) => setTable(e.target.value)}>
            {["performance_cells", "assessment_cells", "topic_cells", "question_cells"].map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </Select>
        </div>
        <div>
          <Label htmlFor="e-format">{tr("Format")}</Label>
          <Select id="e-format" value={format} onChange={(e) => setFormat(e.target.value)}>
            <option value="csv">CSV</option>
            <option value="parquet">Parquet</option>
          </Select>
        </div>
        <div className="md:col-span-4">
          <Label htmlFor="e-why">Justification (reviewed by an approver)</Label>
          <Textarea id="e-why" rows={2} value={justification} onChange={(e) => setJustification(e.target.value)} minLength={20} required />
        </div>
        <div>
          <Button type="submit" variant="secondary" disabled={request.isPending}>
            {tr("Request export")}
          </Button>
        </div>
        {request.error ? (
          <div className="md:col-span-4">
            <Alert>{(request.error as ApiError).message}</Alert>
          </div>
        ) : null}
      </form>
      <Table head={["Table", "Format", "Status", "Requested", "Expires", "Downloads", ""]}>
        {detail.exports.length === 0 ? <EmptyRow colSpan={7}>{tr("No export requests.")}</EmptyRow> : null}
        {detail.exports.map((e) => (
          <tr key={e.id}>
            <Td className="font-mono text-xs">{e.gold_table}</Td>
            <Td>{e.file_format}</Td>
            <Td>
              <Badge tone={e.status === "approved" ? "success" : e.status === "rejected" ? "danger" : "warning"}>{e.status}</Badge>
            </Td>
            <Td>{formatDate(e.created_at)}</Td>
            <Td>{formatDate(e.expires_at)}</Td>
            <Td className="tabular-nums">{e.downloads}</Td>
            <Td className="text-right">
              {e.status === "approved" ? (
                <a className="text-sm font-medium text-emerald-700 hover:underline" href={`/api/v1/research/exports/${e.id}/download`}>
                  {tr("Download")}
                </a>
              ) : null}
            </Td>
          </tr>
        ))}
      </Table>
    </>
  );
}

export default function ProjectPage() {
  const id = useRouteId();
  const { data: me } = useMe();
  const detail = useQuery({ queryKey: ["research-project", id], queryFn: () => api<ProjectDetail>(`/research/projects/${id}`) });
  if (detail.error) return <Alert>{(detail.error as ApiError).message}</Alert>;
  const d = detail.data;
  if (!d) return <p className="text-sm text-slate-500">{tr("Loading…")}</p>;
  const canWrite = can(me, "dataset:export:request");

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <Link href="/research" className="text-sm text-slate-500 hover:underline">
          {tr("← Research")}
        </Link>
        <h1 className="text-xl font-semibold text-slate-900">{d.project.title}</h1>
        {d.project.is_synthetic ? <SyntheticBadge /> : null}
        <a className="ml-auto text-sm font-medium text-emerald-700 hover:underline" href={`/api/v1/research/projects/${d.project.id}/report.md`}>
          Download report (Markdown)
        </a>
      </div>
      <p className="text-sm text-slate-700">{d.project.research_question}</p>

      <Card>
        <CardHeader
          title={tr("Analyses")}
          description={tr("Run on the newest approved gold version and pinned to it. Suppressed cells are excluded. Re-run to verify the same result hash.")}
        />
        {canWrite ? <AddAnalysis detail={d} /> : null}
        {d.analyses.length === 0 ? <p className="px-5 py-6 text-sm text-slate-500">{tr("No analyses yet.")}</p> : null}
        {d.analyses.map((a) => (
          <AnalysisCard key={a.id} analysis={a} projectId={d.project.id} />
        ))}
      </Card>

      {canWrite ? (
        <Card>
          <CardHeader
            title={tr("Data exports")}
            description={tr("Non-suppressed gold cells only. Another person with export-approval rights must approve; downloads expire after 7 days and are audited.")}
          />
          <Exports detail={d} />
        </Card>
      ) : null}
    </div>
  );
}
