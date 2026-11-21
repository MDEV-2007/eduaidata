"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyRow,
  Input,
  Label,
  Select,
  SyntheticBadge,
  Table,
  Td,
  Textarea,
} from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { can, formatDate, useMe } from "@/lib/session";
import type { DataContract, DataSource, Organization } from "@/lib/types";
import { tr } from "@/lib/i18n";

const KEY = ["sources"] as const;
const QUALITY_TONE = { unknown: "neutral", healthy: "success", degraded: "warning", failing: "danger" } as const;
const CONTRACT_TONE = { draft: "warning", active: "success", deprecated: "neutral", retired: "neutral" } as const;

function CreateSource({ organizations }: { organizations: Organization[] }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({ organization_id: "", name: "", slug: "", source_type: "synthetic" });
  const create = useMutation({
    mutationFn: () => api<DataSource>("/sources", { method: "POST", body: form }),
    onSuccess: () => {
      setForm((f) => ({ ...f, name: "", slug: "" }));
      return queryClient.invalidateQueries({ queryKey: KEY });
    },
  });
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="grid grid-cols-1 gap-3 border-b border-slate-200 px-5 py-4 md:grid-cols-5">
      <div>
        <Label htmlFor="s-org">{tr("Organization")}</Label>
        <Select id="s-org" value={form.organization_id} onChange={set("organization_id")} required>
          <option value="">{tr("Select…")}</option>
          {organizations.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </Select>
      </div>
      <div>
        <Label htmlFor="s-name">{tr("Name")}</Label>
        <Input id="s-name" value={form.name} onChange={set("name")} required minLength={2} />
      </div>
      <div>
        <Label htmlFor="s-slug">{tr("Slug")}</Label>
        <Input id="s-slug" value={form.slug} onChange={set("slug")} pattern="[a-z0-9][a-z0-9\-]{1,62}" required />
      </div>
      <div>
        <Label htmlFor="s-type">{tr("Type")}</Label>
        <Select id="s-type" value={form.source_type} onChange={set("source_type")}>
          <option value="synthetic">{tr("Synthetic")}</option>
          <option value="platform">{tr("Platform")}</option>
          <option value="institution">{tr("Institution")}</option>
          <option value="public_dataset">{tr("Public dataset")}</option>
        </Select>
      </div>
      <div className="flex items-end">
        <Button type="submit" disabled={create.isPending}>
          {tr("Register source")}
        </Button>
      </div>
      {create.error ? (
        <div className="md:col-span-5">
          <Alert>{(create.error as ApiError).message}</Alert>
        </div>
      ) : null}
    </form>
  );
}

function Contracts({ source, canManage, canApprove }: { source: DataSource; canManage: boolean; canApprove: boolean }) {
  const queryClient = useQueryClient();
  const key = ["contracts", source.id];
  const [document, setDocument] = useState("");
  const contracts = useQuery({ queryKey: key, queryFn: () => api<DataContract[]>(`/sources/${source.id}/contracts`) });
  const draft = useMutation({
    mutationFn: () => api<DataContract>(`/sources/${source.id}/contracts`, { method: "POST", body: { document } }),
    onSuccess: () => {
      setDocument("");
      return queryClient.invalidateQueries({ queryKey: key });
    },
  });
  const approve = useMutation({
    mutationFn: (id: string) => api<DataContract>(`/contracts/${id}/approve`, { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: key }),
  });
  const [labels, setLabels] = useState("");
  const uploadLabels = useMutation({
    mutationFn: async () => {
      let parsed: Record<string, { key: string; label: string }[]>;
      try {
        parsed = JSON.parse(labels) as Record<string, { key: string; label: string }[]>;
      } catch {
        throw new ApiError(400, "invalid_json", "Labels must be JSON: {\"subject\": [{\"key\", \"label\"}], ...}");
      }
      let updated = 0;
      for (const [kind, items] of Object.entries(parsed)) {
        const result = await api<{ updated: number }>(`/sources/${source.id}/labels`, {
          method: "PUT",
          body: { kind, items },
        });
        updated += result.updated;
      }
      return updated;
    },
    onSuccess: () => setLabels(""),
  });
  const error = (draft.error ?? approve.error ?? contracts.error ?? uploadLabels.error) as ApiError | null;

  return (
    <div className="space-y-3 bg-slate-50 px-5 py-4">
      <Table head={["Dataset", "Version", "Status", "Approved", ""]}>
        {contracts.data?.length === 0 ? <EmptyRow colSpan={5}>{tr("No contracts yet.")}</EmptyRow> : null}
        {contracts.data?.map((c) => (
          <tr key={c.id}>
            <Td className="font-mono text-xs">{c.dataset}</Td>
            <Td>{c.version}</Td>
            <Td>
              <Badge tone={CONTRACT_TONE[c.status]}>{c.status}</Badge>
            </Td>
            <Td>{formatDate(c.approved_at)}</Td>
            <Td className="text-right">
              {canApprove && c.status === "draft" ? (
                <Button variant="secondary" onClick={() => approve.mutate(c.id)} disabled={approve.isPending}>
                  {tr("Approve")}
                </Button>
              ) : null}
            </Td>
          </tr>
        ))}
      </Table>
      {canManage ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            draft.mutate();
          }}
          className="space-y-2"
        >
          <Label htmlFor={`doc-${source.id}`}>New contract (YAML, see docs/DATA_CONTRACTS.md)</Label>
          <Textarea id={`doc-${source.id}`} rows={8} value={document} onChange={(e) => setDocument(e.target.value)} />
          <Button type="submit" variant="secondary" disabled={draft.isPending || document.length < 10}>
            {tr("Submit draft")}
          </Button>
        </form>
      ) : null}
      {canManage ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            uploadLabels.mutate();
          }}
          className="space-y-2"
        >
          <Label htmlFor={`labels-${source.id}`}>
            Names for subjects, topics, assessments and questions (labels.json; keys are the source keys)
          </Label>
          <Textarea id={`labels-${source.id}`} rows={4} value={labels} onChange={(e) => setLabels(e.target.value)} />
          <div className="flex items-center gap-3">
            <Button type="submit" variant="secondary" disabled={uploadLabels.isPending || labels.length < 2}>
              {tr("Upload labels")}
            </Button>
            {uploadLabels.data !== undefined ? (
              <span className="text-xs text-slate-500">{uploadLabels.data} labels saved</span>
            ) : null}
          </div>
        </form>
      ) : null}
      {error ? <Alert>{error.message}</Alert> : null}
    </div>
  );
}

export default function SourcesPage() {
  const { data: me } = useMe();
  const [open, setOpen] = useState<string | null>(null);
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }) });
  const sources = useQuery({ queryKey: KEY, queryFn: () => api<DataSource[]>("/sources", { query: { limit: 200 } }) });
  const orgName = new Map(orgs.data?.map((o) => [o.id, o.name]));

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Data Sources")}</h1>
      <Card>
        <CardHeader title={tr("Registry")} description={tr("Every source delivers data only through an active, approved contract.")} />
        {can(me, "source:manage") ? <CreateSource organizations={orgs.data ?? []} /> : null}
        {sources.error ? (
          <div className="p-5">
            <Alert>{(sources.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Source", "Organization", "Type", "Quality", "Last success", "Last failure", ""]}>
            {sources.isPending ? <EmptyRow colSpan={7}>{tr("Loading…")}</EmptyRow> : null}
            {sources.data?.length === 0 ? <EmptyRow colSpan={7}>{tr("No data sources registered.")}</EmptyRow> : null}
            {sources.data?.map((s) => (
              <SourceRows
                key={s.id}
                source={s}
                orgName={orgName.get(s.organization_id) ?? "—"}
                open={open === s.id}
                onToggle={() => setOpen(open === s.id ? null : s.id)}
                canManage={can(me, "source:manage")}
                canApprove={can(me, "contract:approve")}
              />
            ))}
          </Table>
        )}
      </Card>
    </div>
  );
}

function SourceRows(props: {
  source: DataSource;
  orgName: string;
  open: boolean;
  onToggle: () => void;
  canManage: boolean;
  canApprove: boolean;
}) {
  const s = props.source;
  return (
    <>
      <tr>
        <Td>
          <p className="font-medium text-slate-900">{s.name}</p>
          <p className="font-mono text-xs text-slate-500">{s.slug}</p>
        </Td>
        <Td>{props.orgName}</Td>
        <Td>{s.is_synthetic ? <SyntheticBadge /> : <Badge>{s.source_type}</Badge>}</Td>
        <Td>
          <Badge tone={QUALITY_TONE[s.data_quality_status]}>{s.data_quality_status}</Badge>
        </Td>
        <Td>{formatDate(s.last_successful_sync_at)}</Td>
        <Td>{formatDate(s.last_failed_sync_at)}</Td>
        <Td className="text-right">
          <Button variant="ghost" onClick={props.onToggle} aria-expanded={props.open}>
            {props.open ? tr("Hide contracts") : "Contracts"}
          </Button>
        </Td>
      </tr>
      {props.open ? (
        <tr>
          <td colSpan={7} className="p-0">
            <Contracts source={s} canManage={props.canManage} canApprove={props.canApprove} />
          </td>
        </tr>
      ) : null}
    </>
  );
}
