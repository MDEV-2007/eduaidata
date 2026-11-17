"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, SyntheticBadge, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { can, formatDate, useMe } from "@/lib/session";
import type { DatasetSummary, DatasetVersion, Organization } from "@/lib/types";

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
  const orgName = new Map(orgs.data?.map((o) => [o.id, o.name]));
  const canPromote = can(me, "dataset:promote");

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">Datasets</h1>
      <Card>
        <CardHeader
          title="Catalog"
          description="Silver is restricted row-level data; approving a silver version only allows ML training on it. Gold is aggregated and suppressed, and is published only after review."
        />
        {datasets.error ? (
          <div className="p-5">
            <Alert>{(datasets.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Dataset", "Organization", "Layer", "Version", "Rows", "Quality", "Privacy", "Created", ""]}>
            {datasets.isPending ? <EmptyRow colSpan={9}>Loading…</EmptyRow> : null}
            {datasets.data?.length === 0 ? <EmptyRow colSpan={9}>No datasets yet. Import data to create them.</EmptyRow> : null}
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
                    {canPromote && d.layer === "silver" && v?.privacy_status === "restricted" ? (
                      <Button variant="secondary" onClick={() => review.mutate({ id: v.id, approve: true })} disabled={review.isPending}>
                        Approve for ML
                      </Button>
                    ) : null}
                    {canPromote && v?.privacy_status === "pending_review" ? (
                      <span className="inline-flex gap-2">
                        <Button variant="secondary" onClick={() => review.mutate({ id: v.id, approve: true })} disabled={review.isPending}>
                          Approve
                        </Button>
                        <Button variant="ghost" onClick={() => review.mutate({ id: v.id, approve: false })} disabled={review.isPending}>
                          Reject
                        </Button>
                      </span>
                    ) : null}
                  </Td>
                </tr>
              );
            })}
          </Table>
        )}
        {review.error ? (
          <div className="p-5">
            <Alert>{(review.error as ApiError).message}</Alert>
          </div>
        ) : null}
      </Card>
    </div>
  );
}
