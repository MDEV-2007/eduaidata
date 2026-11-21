"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { detailHref } from "@/lib/routes";
import { useState } from "react";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Label, Select, SyntheticBadge, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { type ModelVersion, MODEL_TASK_LABEL, statusTone } from "@/lib/ml";
import { can, formatDate, useMe } from "@/lib/session";
import type { Organization } from "@/lib/types";
import { tr } from "@/lib/i18n";

const KEY = ["ml-versions"] as const;

function TrainForm({ organizations }: { organizations: Organization[] }) {
  const queryClient = useQueryClient();
  const [org, setOrg] = useState("");
  const [synthetic, setSynthetic] = useState("true");
  const [task, setTask] = useState("performance_prediction");
  const train = useMutation({
    mutationFn: () =>
      api<ModelVersion>("/ml/training-runs", {
        method: "POST",
        body: { organization_id: org || organizations[0]?.id, synthetic: synthetic === "true", task },
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });
  return (
    <div className="space-y-3 border-b border-slate-200 px-5 py-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="w-56">
          <Label htmlFor="t-org">{tr("Organization")}</Label>
          <Select id="t-org" value={org} onChange={(e) => setOrg(e.target.value)}>
            {organizations.map((o) => (
              <option key={o.id} value={o.id}>
                {o.name}
              </option>
            ))}
          </Select>
        </div>
        <div className="w-32">
          <Label htmlFor="t-data">{tr("Data")}</Label>
          <Select id="t-data" value={synthetic} onChange={(e) => setSynthetic(e.target.value)}>
            <option value="true">{tr("Synthetic")}</option>
            <option value="false">{tr("Real")}</option>
          </Select>
        </div>
        <div className="w-60">
          <Label htmlFor="t-task">{tr("Task")}</Label>
          <Select id="t-task" value={task} onChange={(e) => setTask(e.target.value)}>
            {Object.entries(MODEL_TASK_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
        </div>
        <Button onClick={() => train.mutate()} disabled={train.isPending || organizations.length === 0}>
          {tr("Request training")}
        </Button>
      </div>
      <p className="text-xs text-slate-500">
        {tr("Training uses the current silver data only after it has been approved for ML use (Datasets page).")}
      </p>
      {train.error ? <Alert>{(train.error as ApiError).message}</Alert> : null}
    </div>
  );
}

export default function ModelsPage() {
  const { data: me } = useMe();
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }) });
  const versions = useQuery({
    queryKey: KEY,
    queryFn: () => api<ModelVersion[]>("/ml/versions"),
    refetchInterval: (q) =>
      q.state.data?.some((v) => v.training_status === "queued" || v.training_status === "training") ? 3000 : false,
  });
  const orgName = new Map(orgs.data?.map((o) => [o.id, o.name]));

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("AI models")}</h1>
      <Card>
        <CardHeader
          title={tr("Model registry")}
          description={tr("Every version records its training data, parameters, evaluation and approvals. Outputs describe groups, never individual learners.")}
        />
        {can(me, "model:train") ? <TrainForm organizations={orgs.data ?? []} /> : null}
        {versions.error ? (
          <div className="p-5">
            <Alert>{(versions.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Model", "Organization", "Algorithm", "Training", "Review", "Deployment", "Key metric", "Created", ""]}>
            {versions.isPending ? <EmptyRow colSpan={9}>{tr("Loading…")}</EmptyRow> : null}
            {versions.data?.length === 0 ? <EmptyRow colSpan={9}>{tr("No models trained yet.")}</EmptyRow> : null}
            {versions.data?.map((v) => (
              <tr key={v.id}>
                <Td>
                  <span className="font-medium text-slate-900">
                    {MODEL_TASK_LABEL[v.task]} v{v.version}
                  </span>{" "}
                  {v.is_synthetic ? <SyntheticBadge /> : null}
                </Td>
                <Td>{orgName.get(v.organization_id) ?? "—"}</Td>
                <Td className="font-mono text-xs">{v.algorithm ?? "—"}</Td>
                <Td>
                  <Badge tone={statusTone(v.training_status)}>{v.training_status.replace("_", " ")}</Badge>
                </Td>
                <Td>
                  <Badge tone={statusTone(v.approval_status)}>{v.approval_status.replace("_", " ")}</Badge>
                </Td>
                <Td>
                  <Badge tone={statusTone(v.deployment_status)}>{v.deployment_status.replace("_", " ")}</Badge>
                </Td>
                <Td className="tabular-nums">
                  {v.task === "performance_prediction"
                    ? v.metrics.rmse !== undefined
                      ? `RMSE ${String(v.metrics.rmse)}`
                      : "—"
                    : v.metrics.items !== undefined
                      ? `${String(v.metrics.items)} items`
                      : "—"}
                </Td>
                <Td className="whitespace-nowrap">{formatDate(v.created_at)}</Td>
                <Td className="text-right">
                  <Link href={detailHref("/ml", v.id)} className="text-sm font-medium text-emerald-700 hover:underline">
                    {tr("Details")}
                  </Link>
                </Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </div>
  );
}
