"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, SyntheticBadge, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { can, formatDate, useMe } from "@/lib/session";
import type { DatasetSummary, DatasetVersion, Organization, VersionReview } from "@/lib/types";
import { tr } from "@/lib/i18n";

const KEY = ["datasets"] as const;
const PRIVACY_TONE = {
  restricted: "neutral",
  pending_review: "warning",
  approved: "success",
  rejected: "danger",
  stale: "danger",
} as const;

export default function DatasetsPage() {
  const { data: me } = useMe();
  const queryClient = useQueryClient();
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }) });
  const datasets = useQuery({ queryKey: KEY, queryFn: () => api<DatasetSummary[]>("/datasets") });
  const review = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      api<DatasetVersion>(`/datasets/versions/${id}/${approve ? "approve" : "reject"}`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });
  const [selected, setSelected] = useState<string | null>(null);
  const summary = useQuery({
    queryKey: ["datasets", "review", selected],
    queryFn: () => api<VersionReview>(`/datasets/versions/${selected}/review`),
    enabled: selected !== null,
  });
  const orgName = new Map(orgs.data?.map((o) => [o.id, o.name]));
  const canPromote = can(me, "dataset:promote");

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Datasets")}</h1>
      <Card>
        <CardHeader
          title={tr("Catalog")}
          description={tr("Silver is restricted row-level data; approving a silver version only allows ML training on it. Gold is aggregated and suppressed, and is published only after review.")}
        />
        {datasets.error ? (
          <div className="p-5">
            <Alert>{(datasets.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Dataset", "Organization", "Layer", "Version", "Rows", "Quality", "Privacy", "Created", ""]}>
            {datasets.isPending ? <EmptyRow colSpan={9}>{tr("Loading…")}</EmptyRow> : null}
            {datasets.data?.length === 0 ? <EmptyRow colSpan={9}>{tr("No datasets yet. Import data to create them.")}</EmptyRow> : null}
            {datasets.data?.map((d) => {
              const v = d.current_version;
              return (
                <tr key={d.id}>
                  <Td>
                    <span className="font-mono text-xs">{d.name}</span> {d.is_synthetic ? <SyntheticBadge /> : null}
                  </Td>
                  <Td>{orgName.get(d.organization_id) ?? "—"}</Td>
                  <Td>
                    <Badge>{d.layer}</Badge>
                  </Td>
                  <Td>{v ? `v${v.version}` : "—"}</Td>
                  <Td>{v?.row_count.toLocaleString() ?? "—"}</Td>
                  <Td>{v ? `${Number(v.quality_score).toFixed(1)}%` : "—"}</Td>
                  <Td>{v ? <Badge tone={PRIVACY_TONE[v.privacy_status]}>{v.privacy_status.replace("_", " ")}</Badge> : "—"}</Td>
                  <Td className="whitespace-nowrap">{formatDate(v?.created_at ?? null)}</Td>
                  <Td className="whitespace-nowrap text-right">
                    {v ? (
                      <Button variant="ghost" onClick={() => setSelected(selected === v.id ? null : v.id)}>
                        {selected === v.id ? "Hide" : "Details"}
                      </Button>
                    ) : null}
                    {canPromote && d.layer === "silver" && v?.privacy_status === "restricted" ? (
                      <Button variant="secondary" onClick={() => review.mutate({ id: v.id, approve: true })} disabled={review.isPending}>
                        {tr("Approve for ML")}
                      </Button>
                    ) : null}
                    {canPromote && v?.privacy_status === "pending_review" ? (
                      <span className="inline-flex gap-2">
                        <Button variant="secondary" onClick={() => review.mutate({ id: v.id, approve: true })} disabled={review.isPending}>
                          {tr("Approve")}
                        </Button>
                        <Button variant="ghost" onClick={() => review.mutate({ id: v.id, approve: false })} disabled={review.isPending}>
                          {tr("Reject")}
                        </Button>
                      </span>
                    ) : null}
                  </Td>
                </tr>
              );
            })}
          </Table>
        )}
        {selected && summary.data ? <ReviewPanel r={summary.data} /> : null}
        {selected && summary.error ? (
          <div className="p-5">
            <Alert>{(summary.error as ApiError).message}</Alert>
          </div>
        ) : null}
        {review.error ? (
          <div className="p-5">
            <Alert>{(review.error as ApiError).message}</Alert>
          </div>
        ) : null}
      </Card>
    </div>
  );
}

function ReviewPanel({ r }: { r: VersionReview }) {
  const suppressed = Object.entries(r.suppressed_cells);
  return (
    <div className="space-y-3 border-t border-slate-200 p-5 text-sm text-slate-700">
      <p className="font-medium text-slate-900">
        {r.dataset.name} v{r.version} · {r.organization.name ?? r.organization.id} · {r.dataset.is_synthetic ? "synthetic" : "real data"} ·{" "}
        {r.status.replace("_", " ")}
      </p>
      <p>
        Contract {r.contract_version ?? "—"} · created {formatDate(r.created_at)} · {r.row_count.toLocaleString()} rows · quality{" "}
        {r.quality_score.toFixed(1)}% · imported {r.accepted_rows.toLocaleString()} · rejected {r.rejected_rows.toLocaleString()}
      </p>
      {r.imports.length ? (
        <Table head={["Source", "Dataset", "Status", "Accepted", "Rejected", "Finished"]}>
          {r.imports.map((i) => (
            <tr key={i.import_job_id}>
              <Td>{i.source ?? "—"}</Td>
              <Td className="font-mono text-xs">{i.dataset}</Td>
              <Td>{i.status}</Td>
              <Td>{(i.accepted_rows ?? 0).toLocaleString()}</Td>
              <Td>{(i.rejected_rows ?? 0).toLocaleString()}</Td>
              <Td className="whitespace-nowrap">{formatDate(i.finished_at)}</Td>
            </tr>
          ))}
        </Table>
      ) : (
        <p>No import jobs in this version&apos;s lineage (e.g. a rebuild after a source purge).</p>
      )}
      <p>
        Suppressed gold cells (fewer than k learners):{" "}
        {suppressed.length ? suppressed.map(([t, n]) => `${t} ${n}`).join(", ") : "none recorded"}
      </p>
      <p>
        {r.review.two_person_required ? "Real data: a second person must review. " : "Synthetic: single review. "}
        {r.review.reason ?? (r.review.you_can_review ? tr("You may review this version.") : tr("You cannot review this version."))}
      </p>
    </div>
  );
}
