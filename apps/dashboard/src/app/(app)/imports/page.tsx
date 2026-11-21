"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { detailHref } from "@/lib/routes";
import { useState, type FormEvent } from "react";
import { Alert, Button, Card, CardHeader, EmptyRow, Input, Label, Select, SyntheticBadge, Table, Td } from "@/components/ui";
import { JobStatusBadge } from "@/components/job-status";
import { ApiError, api } from "@/lib/api";
import { formatDate } from "@/lib/session";
import type { DataContract, DataSource, ImportJob } from "@/lib/types";
import { tr } from "@/lib/i18n";

const KEY = ["imports"] as const;

async function sha256Hex(buffer: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function countRecords(buffer: ArrayBuffer, format: string): number {
  const text = new TextDecoder().decode(buffer);
  const lines = text.split(/\r?\n/).filter((l) => l.trim().length > 0).length;
  return format === "csv" ? Math.max(0, lines - 1) : lines;
}

function UploadForm({ sources }: { sources: DataSource[] }) {
  const queryClient = useQueryClient();
  const [sourceId, setSourceId] = useState("");
  const [contractId, setContractId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [recordCount, setRecordCount] = useState("");
  const [sha, setSha] = useState("");
  const source = sources.find((s) => s.id === sourceId);
  const contracts = useQuery({
    queryKey: ["contracts", sourceId],
    queryFn: () => api<DataContract[]>(`/sources/${sourceId}/contracts`),
    enabled: !!sourceId,
  });
  const active = contracts.data?.filter((c) => c.status === "active") ?? [];
  const contract = active.find((c) => c.id === contractId);
  const format = (contract?.spec.delivery as { format?: string } | undefined)?.format ?? "jsonl";

  async function onFile(selected: File | null) {
    setFile(selected);
    setSha("");
    setRecordCount("");
    if (!selected) return;
    const buffer = await selected.arrayBuffer();
    setSha(await sha256Hex(buffer));
    setRecordCount(String(countRecords(buffer, format)));
  }

  const upload = useMutation({
    mutationFn: async () => {
      if (!file || !contract || !source) throw new ApiError(400, "invalid", "Choose a source, contract and file");
      const body = new FormData();
      body.set("file", file);
      body.set("dataset", contract.dataset);
      body.set("contract_version", contract.version);
      body.set("record_count", recordCount);
      body.set("sha256", sha);
      body.set("is_synthetic", String(source.is_synthetic));
      return api<{ deduplicated: boolean }>(`/sources/${source.id}/imports`, { method: "POST", body });
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    upload.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="grid grid-cols-1 gap-3 border-b border-slate-200 px-5 py-4 md:grid-cols-4">
      <div>
        <Label htmlFor="u-source">{tr("Source")}</Label>
        <Select id="u-source" value={sourceId} onChange={(e) => { setSourceId(e.target.value); setContractId(""); }} required>
          <option value="">{tr("Select…")}</option>
          {sources.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
              {s.is_synthetic ? " (synthetic)" : ""}
            </option>
          ))}
        </Select>
      </div>
      <div>
        <Label htmlFor="u-contract">{tr("Active contract")}</Label>
        <Select id="u-contract" value={contractId} onChange={(e) => setContractId(e.target.value)} required disabled={!sourceId}>
          <option value="">{tr("Select…")}</option>
          {active.map((c) => (
            <option key={c.id} value={c.id}>
              {c.dataset} v{c.version}
            </option>
          ))}
        </Select>
      </div>
      <div className="md:col-span-2">
        <Label htmlFor="u-file">File (.{format})</Label>
        <Input id="u-file" type="file" accept={`.${format}`} onChange={(e) => onFile(e.target.files?.[0] ?? null)} required disabled={!contract} />
      </div>
      <div>
        <Label htmlFor="u-count">{tr("Declared record count")}</Label>
        <Input id="u-count" inputMode="numeric" value={recordCount} onChange={(e) => setRecordCount(e.target.value.replace(/\D/g, ""))} required />
      </div>
      <div className="md:col-span-2">
        <Label htmlFor="u-sha">SHA-256 (computed in your browser)</Label>
        <Input id="u-sha" value={sha} readOnly className="font-mono text-xs" />
      </div>
      <div className="flex items-end">
        <Button type="submit" disabled={upload.isPending || !sha || !recordCount}>
          {upload.isPending ? tr("Uploading…") : "Upload"}
        </Button>
      </div>
      {upload.error ? (
        <div className="md:col-span-4">
          <Alert>{(upload.error as ApiError).message}</Alert>
        </div>
      ) : null}
    </form>
  );
}

export default function ImportsPage() {
  const sources = useQuery({ queryKey: ["sources"], queryFn: () => api<DataSource[]>("/sources", { query: { limit: 200 } }) });
  const jobs = useQuery({
    queryKey: KEY,
    queryFn: () => api<ImportJob[]>("/imports", { query: { limit: 100 } }),
    refetchInterval: (q) => (q.state.data?.some((j) => j.status === "pending" || j.status === "processing") ? 3000 : false),
  });
  const sourceName = new Map(sources.data?.map((s) => [s.id, s.name]));

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Ingestion")}</h1>
      <Card>
        <CardHeader title={tr("Import jobs")} description={tr("Uploads are validated, privacy-checked and loaded by the worker.")} />
        <UploadForm sources={(sources.data ?? []).filter((s) => s.is_active)} />
        {jobs.error ? (
          <div className="p-5">
            <Alert>{(jobs.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Created", "Source", "Dataset", "Status", "Accepted", "Rejected", ""]}>
            {jobs.isPending ? <EmptyRow colSpan={7}>{tr("Loading…")}</EmptyRow> : null}
            {jobs.data?.length === 0 ? <EmptyRow colSpan={7}>{tr("No imports yet.")}</EmptyRow> : null}
            {jobs.data?.map((j) => (
              <tr key={j.id}>
                <Td className="whitespace-nowrap">{formatDate(j.created_at)}</Td>
                <Td>
                  {sourceName.get(j.source_id) ?? "—"} {j.is_synthetic ? <SyntheticBadge /> : null}
                </Td>
                <Td className="font-mono text-xs">{j.dataset}</Td>
                <Td>
                  <JobStatusBadge status={j.status} />
                </Td>
                <Td>{j.accepted_rows?.toLocaleString() ?? "—"}</Td>
                <Td>{j.rejected_rows?.toLocaleString() ?? "—"}</Td>
                <Td className="text-right">
                  <Link href={detailHref("/imports", j.id)} className="text-sm font-medium text-emerald-700 hover:underline">
                    {tr("Report")}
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
