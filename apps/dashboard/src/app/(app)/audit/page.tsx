"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { formatDate } from "@/lib/session";
import type { AuditPage } from "@/lib/types";
import { tr } from "@/lib/i18n";

const OUTCOME_TONE = { success: "success", denied: "danger", failure: "warning" } as const;

export default function AuditPageView() {
  const query = useInfiniteQuery({
    queryKey: ["audit-logs"],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) => api<AuditPage>("/audit-logs", { query: { limit: 50, before_id: pageParam } }),
    getNextPageParam: (last) => last.next_before_id ?? undefined,
  });
  const rows = query.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Audit Logs")}</h1>
      <Card>
        <CardHeader title={tr("Events")} description={tr("Append-only record of security-relevant actions, newest first.")} />
        {query.error ? (
          <div className="p-5">
            <Alert>{(query.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Time", "Action", "Outcome", "Actor", "Resource", "Request"]}>
            {query.isPending ? <EmptyRow colSpan={6}>{tr("Loading…")}</EmptyRow> : null}
            {!query.isPending && rows.length === 0 ? <EmptyRow colSpan={6}>{tr("No events.")}</EmptyRow> : null}
            {rows.map((e) => (
              <tr key={e.id}>
                <Td className="whitespace-nowrap">{formatDate(e.occurred_at)}</Td>
                <Td className="font-mono text-xs">{e.action}</Td>
                <Td>
                  <Badge tone={OUTCOME_TONE[e.outcome as keyof typeof OUTCOME_TONE] ?? "neutral"}>{e.outcome}</Badge>
                </Td>
                <Td className="font-mono text-xs">
                  {e.actor_type}
                  {e.actor_id ? ` · ${e.actor_id.slice(0, 8)}` : ""}
                </Td>
                <Td className="font-mono text-xs">
                  {e.resource_type ? `${e.resource_type} · ${e.resource_id?.slice(0, 8) ?? ""}` : "—"}
                </Td>
                <Td className="font-mono text-xs text-slate-500">{e.request_id?.slice(0, 8) ?? "—"}</Td>
              </tr>
            ))}
          </Table>
        )}
        {query.hasNextPage ? (
          <div className="border-t border-slate-200 px-5 py-3">
            <Button variant="secondary" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
              {tr("Load older")}
            </Button>
          </div>
        ) : null}
      </Card>
    </div>
  );
}
