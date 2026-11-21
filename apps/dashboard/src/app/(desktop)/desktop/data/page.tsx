"use client";

import { useQuery } from "@tanstack/react-query";
import { Database, Gauge, Layers, Upload } from "lucide-react";
import Link from "next/link";
import {
  DTable,
  DTd,
  PageHeader,
  Panel,
  Pill,
  QueryState,
  Stat,
  StatusText,
  type Tone,
} from "@/components/desktop/kit";
import { api } from "@/lib/api";
import { POLL_MS, bytes, count, localTime } from "@/lib/desktop";
import { detailHref } from "@/lib/routes";
import type { DataSource, DatasetSummary, ImportJob } from "@/lib/types";
import { tr } from "@/lib/i18n";

interface StorageReport {
  databases: {
    postgres: { healthy: boolean; bytes: number | null };
    clickhouse: {
      healthy: boolean;
      bytes: number | null;
      by_database: Record<string, { bytes: number; rows: number }>;
    };
  };
}

const QUALITY_TONE: Record<DataSource["data_quality_status"], Tone> = {
  healthy: "ok",
  degraded: "warn",
  failing: "bad",
  unknown: "idle",
};

function rejectRate(job: ImportJob): number | null {
  if (job.total_rows === null || job.total_rows === 0 || job.rejected_rows === null) return null;
  return job.rejected_rows / job.total_rows;
}

export default function DataCenterPage() {
  const storage = useQuery({
    queryKey: ["operations", "storage"],
    queryFn: () => api<StorageReport>("/operations/storage"),
    refetchInterval: POLL_MS * 4,
  });
  const datasets = useQuery({ queryKey: ["datasets"], queryFn: () => api<DatasetSummary[]>("/datasets") });
  const sources = useQuery({
    queryKey: ["sources"],
    queryFn: () => api<DataSource[]>("/sources", { query: { limit: 200 } }),
  });
  const imports = useQuery({
    queryKey: ["imports", "recent"],
    queryFn: () => api<ImportJob[]>("/imports", { query: { limit: 25 } }),
    refetchInterval: POLL_MS,
  });
  const db = storage.data?.databases;
  const ch = db ? Object.entries(db.clickhouse.by_database) : [];

  return (
    <>
      <PageHeader title={tr("Data Center")} subtitle={tr("Read-only inventory of the local warehouse and operational database.")} />
      <div className="grid grid-cols-12 gap-4">
        <Panel title={tr("Storage")} icon={<Database className="size-3.5" />} className="col-span-12 lg:col-span-5">
          <QueryState isPending={storage.isPending} error={storage.error} />
          {db ? (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-4">
                <Stat
                  label="PostgreSQL"
                  value={bytes(db.postgres.bytes)}
                  hint={<StatusText tone={db.postgres.healthy ? "ok" : "bad"}>{db.postgres.healthy ? "healthy" : "unreachable"}</StatusText>}
                />
                <Stat
                  label="ClickHouse"
                  value={bytes(db.clickhouse.bytes)}
                  hint={<StatusText tone={db.clickhouse.healthy ? "ok" : "bad"}>{db.clickhouse.healthy ? "healthy" : "unreachable"}</StatusText>}
                />
              </div>
              <DTable head={["Warehouse layer", "Rows", "Size"]} empty={ch.length === 0 ? tr("No warehouse data yet.") : undefined}>
                {ch.map(([name, v]) => (
                  <tr key={name}>
                    <DTd className="font-mono text-xs">{name}</DTd>
                    <DTd className="font-mono tabular-nums">{count(v.rows)}</DTd>
                    <DTd className="font-mono tabular-nums">{bytes(v.bytes)}</DTd>
                  </tr>
                ))}
              </DTable>
            </div>
          ) : null}
        </Panel>

        <Panel title={tr("Sources & data quality")} icon={<Gauge className="size-3.5" />} className="col-span-12 lg:col-span-7">
          <QueryState isPending={sources.isPending} error={sources.error} />
          {sources.data ? (
            <DTable
              head={["Source", "Type", "Quality", tr("Last successful sync"), "Last failure"]}
              empty={sources.data.length === 0 ? tr("No data source registered.") : undefined}
            >
              {sources.data.map((s) => (
                <tr key={s.id}>
                  <DTd>
                    {s.name} {s.is_active ? null : <Pill tone="warn">{tr("inactive")}</Pill>}
                  </DTd>
                  <DTd>{s.is_synthetic ? <Pill tone="info">{tr("synthetic")}</Pill> : <Pill>{s.source_type}</Pill>}</DTd>
                  <DTd>
                    <StatusText tone={QUALITY_TONE[s.data_quality_status]}>{s.data_quality_status}</StatusText>
                  </DTd>
                  <DTd>{localTime(s.last_successful_sync_at)}</DTd>
                  <DTd>{localTime(s.last_failed_sync_at)}</DTd>
                </tr>
              ))}
            </DTable>
          ) : null}
        </Panel>

        <Panel title={tr("Dataset inventory")} icon={<Layers className="size-3.5" />} className="col-span-12">
          <QueryState isPending={datasets.isPending} error={datasets.error} />
          {datasets.data ? (
            <DTable
              head={["Dataset", "Layer", "Schema", "Current version", "Rows", "Quality score", "Privacy review", "Created"]}
              empty={datasets.data.length === 0 ? tr("No dataset versions prepared yet.") : undefined}
            >
              {datasets.data.map((d) => (
                <tr key={d.id}>
                  <DTd>
                    {d.name} {d.is_synthetic ? <Pill tone="info">{tr("synthetic")}</Pill> : null}
                  </DTd>
                  <DTd>
                    <Pill tone={d.layer === "gold" ? "ok" : "idle"}>{d.layer}</Pill>
                  </DTd>
                  <DTd className="font-mono text-xs">{d.schema_version}</DTd>
                  <DTd className="font-mono text-xs">{d.current_version ? `v${d.current_version.version}` : "—"}</DTd>
                  <DTd className="font-mono tabular-nums">{count(d.current_version?.row_count)}</DTd>
                  <DTd className="font-mono tabular-nums">{d.current_version?.quality_score ?? "—"}</DTd>
                  <DTd>
                    {d.current_version ? (
                      <Pill tone={d.current_version.privacy_status === "approved" ? "ok" : d.current_version.privacy_status === "rejected" ? "bad" : "warn"}>
                        {d.current_version.privacy_status.replace("_", " ")}
                      </Pill>
                    ) : (
                      "—"
                    )}
                  </DTd>
                  <DTd>{localTime(d.current_version?.created_at ?? null)}</DTd>
                </tr>
              ))}
            </DTable>
          ) : null}
        </Panel>

        <Panel
          title={tr("Recent imports")}
          icon={<Upload className="size-3.5" />}
          className="col-span-12"
          action={
            <Link href="/imports/" className="text-xs text-emerald-400 hover:underline">
              {tr("Ingestion console")}
            </Link>
          }
        >
          <QueryState isPending={imports.isPending} error={imports.error} />
          {imports.data ? (
            <DTable
              head={["Dataset", "Status", "Accepted", "Rejected", "Reject rate", "Finished"]}
              empty={imports.data.length === 0 ? tr("No import has run yet.") : undefined}
            >
              {imports.data.map((j) => {
                const rate = rejectRate(j);
                return (
                  <tr key={j.id}>
                    <DTd>
                      <Link href={detailHref("/imports", j.id)} className="font-mono text-xs text-emerald-400 hover:underline">
                        {j.dataset}
                      </Link>{" "}
                      {j.is_synthetic ? <Pill tone="info">{tr("synthetic")}</Pill> : null}
                    </DTd>
                    <DTd>
                      <Pill tone={j.status === "completed" ? "ok" : j.status === "failed" ? "bad" : j.status === "partially_completed" ? "warn" : "idle"}>
                        {j.status.replace("_", " ")}
                      </Pill>
                    </DTd>
                    <DTd className="font-mono tabular-nums">{count(j.accepted_rows)}</DTd>
                    <DTd className="font-mono tabular-nums">{count(j.rejected_rows)}</DTd>
                    <DTd className={rate !== null && rate > 0.02 ? "text-amber-300" : ""}>
                      {rate === null ? "—" : `${(rate * 100).toFixed(2)}%`}
                    </DTd>
                    <DTd>{localTime(j.finished_at)}</DTd>
                  </tr>
                );
              })}
            </DTable>
          ) : null}
        </Panel>
      </div>
    </>
  );
}
