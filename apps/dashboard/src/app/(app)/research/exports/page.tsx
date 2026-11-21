"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import type { ExportRequest } from "@/lib/research";
import { formatDate } from "@/lib/session";
import { tr } from "@/lib/i18n";

const KEY = ["research-exports"] as const;

export default function ExportReviewPage() {
  const queryClient = useQueryClient();
  const exports = useQuery({ queryKey: KEY, queryFn: () => api<ExportRequest[]>("/research/exports") });
  const review = useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      api<ExportRequest>(`/research/exports/${id}/${approve ? "approve" : "reject"}`, { method: "POST", body: {} }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Export requests")}</h1>
      <Card>
        <CardHeader
          title={tr("Review queue")}
          description={tr("You cannot approve your own request. Approved exports contain non-suppressed gold cells only.")}
        />
        {exports.error ? (
          <div className="p-5">
            <Alert>{(exports.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Requested", "Table", "Format", "Justification", "Status", ""]}>
            {exports.data?.length === 0 ? <EmptyRow colSpan={6}>{tr("No export requests.")}</EmptyRow> : null}
            {exports.data?.map((e) => (
              <tr key={e.id}>
                <Td className="whitespace-nowrap">{formatDate(e.created_at)}</Td>
                <Td className="font-mono text-xs">{e.gold_table}</Td>
                <Td>{e.file_format}</Td>
                <Td className="max-w-md text-xs">{e.justification}</Td>
                <Td>
                  <Badge tone={e.status === "approved" ? "success" : e.status === "rejected" ? "danger" : "warning"}>{e.status}</Badge>
                </Td>
                <Td className="whitespace-nowrap text-right">
                  {e.status === "pending" ? (
                    <span className="inline-flex gap-2">
                      <Button variant="secondary" onClick={() => review.mutate({ id: e.id, approve: true })} disabled={review.isPending}>
                        {tr("Approve")}
                      </Button>
                      <Button variant="ghost" onClick={() => review.mutate({ id: e.id, approve: false })} disabled={review.isPending}>
                        {tr("Reject")}
                      </Button>
                    </span>
                  ) : null}
                </Td>
              </tr>
            ))}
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
