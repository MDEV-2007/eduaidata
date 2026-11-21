"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouteId } from "@/lib/routes";
import { JobStatusBadge } from "@/components/job-status";
import { Alert, Button, Card, CardHeader, EmptyRow, SyntheticBadge, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { formatDate } from "@/lib/session";
import type { ImportJob } from "@/lib/types";
import { tr } from "@/lib/i18n";

interface Rejection {
  count: number;
  sample_rows: number[];
}

interface GoldEntry {
  version: number;
  rows: number;
  suppressed_cells: number;
}

export default function ImportReportPage() {
  const id = useRouteId();
  const queryClient = useQueryClient();
  const key = ["imports", id];
  const job = useQuery({
    queryKey: key,
    queryFn: () => api<ImportJob>(`/imports/${id}`),
    refetchInterval: (q) => (q.state.data && ["pending", "processing"].includes(q.state.data.status) ? 2000 : false),
  });
  const action = useMutation({
    mutationFn: (kind: "cancel" | "retry") => api<ImportJob>(`/imports/${id}/${kind}`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: key }),
  });

  if (job.error) return <Alert>{(job.error as ApiError).message}</Alert>;
  const j = job.data;
  if (!j) return <p className="text-sm text-slate-500">{tr("Loading…")}</p>;
  const rejections = (j.report.rejections ?? {}) as Record<string, Rejection>;
  const goldReport = (j.report.gold ?? {}) as Record<string, GoldEntry>;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex items-center gap-3">
        <Link href="/imports" className="text-sm text-slate-500 hover:underline">
          {tr("← Ingestion")}
        </Link>
        <h1 className="text-xl font-semibold text-slate-900">{tr("Import report")}</h1>
        <JobStatusBadge status={j.status} />
        {j.is_synthetic ? <SyntheticBadge /> : null}
      </div>

      <Card>
        <CardHeader
          title={j.dataset}
          description={`Job ${j.id}`}
          action={
            j.status === "pending" ? (
              <Button variant="secondary" onClick={() => action.mutate("cancel")}>{tr("Cancel")}</Button>
            ) : j.status === "failed" && j.error_code === "internal_error" ? (
              <Button variant="secondary" onClick={() => action.mutate("retry")}>{tr("Retry")}</Button>
            ) : null
          }
        />
        <dl className="grid grid-cols-2 gap-4 px-5 py-4 text-sm md:grid-cols-4">
          {[
            ["Declared records", j.declared_record_count.toLocaleString()],
            ["Rows read", j.total_rows?.toLocaleString() ?? "—"],
            ["Accepted", j.accepted_rows?.toLocaleString() ?? "—"],
            ["Rejected", j.rejected_rows?.toLocaleString() ?? "—"],
            ["File size", `${(j.file_size_bytes / 1024).toFixed(1)} KiB`],
            ["Created", formatDate(j.created_at)],
            ["Finished", formatDate(j.finished_at)],
            ["Attempts", String(j.attempts)],
          ].map(([label, value]) => (
            <div key={label}>
              <dt className="text-xs text-slate-500">{label}</dt>
              <dd className="text-slate-900">{value}</dd>
            </div>
          ))}
        </dl>
        {j.error_code ? (
          <div className="px-5 pb-4">
            <Alert>
              <span className="font-mono">{j.error_code}</span>: {j.error_message}
            </Alert>
          </div>
        ) : null}
        {action.error ? (
          <div className="px-5 pb-4">
            <Alert>{(action.error as ApiError).message}</Alert>
          </div>
        ) : null}
      </Card>

      <Card>
        <CardHeader title={tr("Rejected rows")} description={tr("Rule and row numbers only; source values are never shown.")} />
        <Table head={["Rule", "Rows", "Sample row numbers"]}>
          {Object.keys(rejections).length === 0 ? <EmptyRow colSpan={3}>{tr("No rejected rows.")}</EmptyRow> : null}
          {Object.entries(rejections).map(([rule, r]) => (
            <tr key={rule}>
              <Td className="font-mono text-xs">{rule}</Td>
              <Td>{r.count.toLocaleString()}</Td>
              <Td className="font-mono text-xs">{r.sample_rows.join(", ")}</Td>
            </tr>
          ))}
        </Table>
      </Card>

      {Object.keys(goldReport).length > 0 ? (
        <Card>
          <CardHeader
            title={tr("Gold datasets rebuilt")}
            description={`Cells describing fewer than ${String(j.report.k_threshold ?? "k")} learners are suppressed.`}
          />
          <Table head={["Dataset", "Version", "Cells", "Suppressed"]}>
            {Object.entries(goldReport).map(([name, g]) => (
              <tr key={name}>
                <Td className="font-mono text-xs">{name}</Td>
                <Td>v{g.version}</Td>
                <Td>{g.rows.toLocaleString()}</Td>
                <Td>{g.suppressed_cells.toLocaleString()}</Td>
              </tr>
            ))}
          </Table>
        </Card>
      ) : null}
    </div>
  );
}
