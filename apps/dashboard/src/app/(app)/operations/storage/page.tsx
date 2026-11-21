"use client";

import { useQuery } from "@tanstack/react-query";
import { Badge, Table, Td } from "@/components/ui";
import { api } from "@/lib/api";
import { tr } from "@/lib/i18n";

interface HistoryRow {
  id: string;
  kind: string;
  status: string;
  created_at: string;
  archive_size: number | null;
  plain_size: number | null;
  chunk_count: number | null;
  chunks_verified_remote: number;
  local: boolean;
  destinations: string[];
  restore_tested_at: string | null;
  error: string | null;
}

interface StorageResponse {
  databases: {
    postgres: { healthy: boolean; bytes: number | null };
    clickhouse: { healthy: boolean; bytes: number | null; by_database: Record<string, { bytes: number; rows: number }> };
  };
  backup_status_stale: boolean;
  backup: null | {
    generated_at: string;
    last_run: null | { backup_id: string; kind: string; seconds: number; ratio: number | null; finished_at: string };
    encryption: { format: string; key_id: string };
    storage: {
      disk: { total_bytes: number; free_bytes: number; level: "ok" | "warning" | "critical" };
      local_backups_bytes: number;
      temporary_bytes: number;
      latest_verified: string | null;
      failed: string[];
      pending_upload: string[];
      restore_tested: string | null;
    };
    telegram: {
      enabled: boolean;
      archived_count: number;
      archived_bytes: number;
      latest: string | null;
      incomplete: string[];
      retention: { keep: number; beyond_target: string[] };
    };
    external: { configured: boolean; connected: boolean; copies: number; latest: string | null };
    history: HistoryRow[];
  };
}

function bytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let v = value;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

const STATUS_TONE: Record<string, "success" | "warning" | "danger" | "neutral"> = {
  archived: "success",
  local_verified: "warning",
  failed: "danger",
  creating: "neutral",
};

function Tile({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: "danger" | "warning" }) {
  const color = tone === "danger" ? "text-red-700" : tone === "warning" ? "text-amber-700" : "text-slate-900";
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-4 py-3">
      <p className="text-xs text-slate-500">{label}</p>
      <p className={`mt-1 font-semibold ${value.length > 14 ? "break-all font-mono text-xs" : "text-lg"} ${color}`}>
        {value}
      </p>
      {hint ? <p className="mt-0.5 text-[11px] text-slate-400">{hint}</p> : null}
    </div>
  );
}

export default function StoragePage() {
  const query = useQuery({
    queryKey: ["operations", "storage"],
    queryFn: () => api<StorageResponse>("/operations/storage"),
    refetchInterval: 60_000,
  });
  const data = query.data;
  const b = data?.backup;
  const disk = b?.storage.disk;

  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Backups &amp; storage</h1>
        <p className="mt-1 text-sm text-slate-500">
          Encrypted local, Telegram and external-disk copies. Refreshes every minute; backup figures come from the
          backup service snapshot (every 15 minutes).
        </p>
      </div>
      {query.error ? (
        <p className="text-sm text-red-700">{tr("Could not load storage status (platform administrators only).")}</p>
      ) : null}
      {data ? (
        <>
          {data.backup_status_stale ? (
            <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              {b ? `Backup status is stale (last update ${b.generated_at}). Is the backup service running?` : tr("No backup status yet: the backup service has not reported.")}
            </p>
          ) : null}
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Tile
              label="PostgreSQL"
              value={data.databases.postgres.healthy ? bytes(data.databases.postgres.bytes) : "unreachable"}
              hint={tr("primary database")}
              tone={data.databases.postgres.healthy ? undefined : "danger"}
            />
            <Tile
              label={tr("ClickHouse warehouse")}
              value={data.databases.clickhouse.healthy ? bytes(data.databases.clickhouse.bytes) : "unreachable"}
              hint={Object.entries(data.databases.clickhouse.by_database)
                .map(([db, v]) => `${db.replace("ei_", "")} ${bytes(v.bytes)}`)
                .join(" · ")}
              tone={data.databases.clickhouse.healthy ? undefined : "danger"}
            />
            <Tile
              label={tr("Backup disk free")}
              value={disk ? bytes(disk.free_bytes) : "—"}
              hint={disk ? `of ${bytes(disk.total_bytes)} · ${disk.level}` : undefined}
              tone={disk?.level === "critical" ? "danger" : disk?.level === "warning" ? "warning" : undefined}
            />
            <Tile label={tr("Local backups")} value={bytes(b?.storage.local_backups_bytes)} hint={`temporary ${bytes(b?.storage.temporary_bytes)}`} />
            <Tile label={tr("Latest local backup")} value={b?.storage.latest_verified ?? "—"} hint={b?.last_run ? `${b.last_run.seconds}s · ratio ${b.last_run.ratio ?? "—"}` : undefined} />
            <Tile
              label={tr("Latest Telegram backup")}
              value={b?.telegram.enabled ? (b.telegram.latest ?? "none yet") : "not configured"}
              hint={b ? `${b.telegram.archived_count} archives · ${bytes(b.telegram.archived_bytes)}` : undefined}
            />
            <Tile
              label={tr("Latest external backup")}
              value={!b?.external.configured ? "not configured" : b.external.connected ? (b.external.latest ?? "none yet") : "disk not connected"}
              hint={b?.external.configured ? `${b.external.copies} copies` : undefined}
              tone={b?.external.configured && !b.external.connected ? "warning" : undefined}
            />
            <Tile
              label={tr("Restore drill")}
              value={b?.storage.restore_tested ?? "never"}
              hint={tr("latest backup verified by a test restore")}
              tone={b && !b.storage.restore_tested ? "warning" : undefined}
            />
            <Tile label={tr("Failed backups")} value={String(b?.storage.failed.length ?? 0)} tone={b?.storage.failed.length ? "danger" : undefined} />
            <Tile label={tr("Pending uploads")} value={String(b?.storage.pending_upload.length ?? 0)} tone={b?.storage.pending_upload.length ? "warning" : undefined} />
            <Tile label={tr("Incomplete archives")} value={String(b?.telegram.incomplete.length ?? 0)} tone={b?.telegram.incomplete.length ? "warning" : undefined} />
            <Tile
              label={tr("Telegram retention")}
              value={`${b?.telegram.retention.keep ?? 0} kept`}
              hint={`${b?.telegram.retention.beyond_target.length ?? 0} beyond target (not auto-deleted)`}
            />
          </div>
          {b ? (
            <div className="rounded-lg border border-slate-200 bg-white">
              <div className="flex items-center justify-between px-5 py-3">
                <h2 className="text-sm font-semibold text-slate-900">{tr("Backup history")}</h2>
                <p className="text-xs text-slate-500">
                  {b.encryption.format} · key {b.encryption.key_id}
                </p>
              </div>
              <Table head={["Backup", "Kind", "Status", "Size", "Ratio", "Chunks (remote verified)", "Copies", tr("Restore drill")]}>
                {b.history.map((h) => (
                  <tr key={h.id}>
                    <Td className="font-mono text-xs text-slate-900">{h.id}</Td>
                    <Td>{h.kind}</Td>
                    <Td>
                      <Badge tone={STATUS_TONE[h.status] ?? "neutral"}>{h.status.replace("_", " ")}</Badge>
                      {h.error ? <p className="mt-1 max-w-xs truncate text-[11px] text-red-600" title={h.error}>{h.error}</p> : null}
                    </Td>
                    <Td className="tabular-nums">{bytes(h.archive_size)}</Td>
                    <Td className="tabular-nums">
                      {h.plain_size && h.archive_size ? `${(h.plain_size / h.archive_size).toFixed(2)}×` : "—"}
                    </Td>
                    <Td className="tabular-nums">
                      {h.chunk_count ?? "—"} ({h.chunks_verified_remote})
                    </Td>
                    <Td>{[h.local ? "local" : null, ...h.destinations].filter(Boolean).join(", ") || "—"}</Td>
                    <Td>{h.restore_tested_at ? h.restore_tested_at.slice(0, 16).replace("T", " ") : "—"}</Td>
                  </tr>
                ))}
              </Table>
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
}
