"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Input, Label, Select, SyntheticBadge, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { formatDate } from "@/lib/session";
import type { Organization } from "@/lib/types";
import { tr } from "@/lib/i18n";

interface ApiKey {
  id: string;
  organization_id: string;
  name: string;
  prefix: string;
  scopes: string[];
  is_synthetic: boolean;
  rate_limit_per_minute: number;
  created_at: string;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  rotated_from_id: string | null;
}

interface Usage {
  day: string;
  endpoint: string;
  status_class: string;
  requests: number;
  total_latency_ms: number;
}

const SCOPES = ["analytics:read", "datasets:read", "models:predict"] as const;
const KEY = ["api-keys"] as const;

function keyState(k: ApiKey): { label: string; tone: "success" | "warning" | "danger" | "neutral" } {
  if (k.revoked_at) return { label: tr("revoked"), tone: "danger" };
  if (k.expires_at && new Date(k.expires_at) < new Date()) return { label: tr("expired"), tone: "neutral" };
  if (k.expires_at && new Date(k.expires_at).getTime() - Date.now() < 2 * 86_400_000) return { label: tr("expiring"), tone: "warning" };
  return { label: tr("active"), tone: "success" };
}

function IssuedSecret({ secret, onDone }: { secret: string; onDone: () => void }) {
  return (
    <div className="space-y-2 border-b border-amber-200 bg-amber-50 px-5 py-4">
      <p className="text-sm font-medium text-amber-900">{tr("Copy this key now. It will not be shown again.")}</p>
      <code className="block break-all rounded bg-white px-3 py-2 font-mono text-sm text-slate-900">{secret}</code>
      <div className="flex gap-2">
        <Button variant="secondary" onClick={() => void navigator.clipboard.writeText(secret)}>
          {tr("Copy")}
        </Button>
        <Button variant="ghost" onClick={onDone}>
          {tr("I have stored it")}
        </Button>
      </div>
    </div>
  );
}

function CreateKey({ organizations, onIssued }: { organizations: Organization[]; onIssued: (secret: string) => void }) {
  const queryClient = useQueryClient();
  const [org, setOrg] = useState("");
  const [name, setName] = useState("");
  const [synthetic, setSynthetic] = useState("true");
  const [scopes, setScopes] = useState<string[]>(["analytics:read"]);
  const [limit, setLimit] = useState("60");
  const create = useMutation({
    mutationFn: () =>
      api<{ api_key: string }>("/api-keys", {
        method: "POST",
        body: {
          organization_id: org || organizations[0]?.id,
          name,
          scopes,
          synthetic: synthetic === "true",
          rate_limit_per_minute: Number(limit),
        },
      }),
    onSuccess: (data) => {
      setName("");
      onIssued(data.api_key);
      return queryClient.invalidateQueries({ queryKey: KEY });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="grid grid-cols-1 gap-3 border-b border-slate-200 px-5 py-4 md:grid-cols-5">
      <div>
        <Label htmlFor="k-org">{tr("Organization")}</Label>
        <Select id="k-org" value={org} onChange={(e) => setOrg(e.target.value)}>
          {organizations.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </Select>
      </div>
      <div className="md:col-span-2">
        <Label htmlFor="k-name">Name (who uses it)</Label>
        <Input id="k-name" value={name} onChange={(e) => setName(e.target.value)} minLength={3} required />
      </div>
      <div>
        <Label htmlFor="k-data">{tr("Data")}</Label>
        <Select id="k-data" value={synthetic} onChange={(e) => setSynthetic(e.target.value)}>
          <option value="true">{tr("Synthetic")}</option>
          <option value="false">{tr("Real")}</option>
        </Select>
      </div>
      <div>
        <Label htmlFor="k-limit">{tr("Requests / minute")}</Label>
        <Input id="k-limit" inputMode="numeric" value={limit} onChange={(e) => setLimit(e.target.value.replace(/\D/g, ""))} required />
      </div>
      <fieldset className="md:col-span-4">
        <legend className="mb-1 text-xs font-medium text-slate-600">{tr("Scopes")}</legend>
        <div className="flex flex-wrap gap-4">
          {SCOPES.map((s) => (
            <label key={s} className="inline-flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={scopes.includes(s)}
                onChange={(e) => setScopes((cur) => (e.target.checked ? [...cur, s] : cur.filter((x) => x !== s)))}
              />
              <span className="font-mono text-xs">{s}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <div className="flex items-end">
        <Button type="submit" disabled={create.isPending || scopes.length === 0}>
          {tr("Create key")}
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

function UsagePanel({ keyId }: { keyId: string }) {
  const usage = useQuery({ queryKey: ["api-usage", keyId], queryFn: () => api<Usage[]>(`/api-keys/${keyId}/usage`) });
  const rows = usage.data ?? [];
  return (
    <div className="bg-slate-50 px-5 py-3">
      <Table head={["Day", "Endpoint", "Status", "Requests", "Avg latency"]}>
        {rows.length === 0 ? <EmptyRow colSpan={5}>{tr("No requests in the last 30 days.")}</EmptyRow> : null}
        {rows.map((u) => (
          <tr key={`${u.day}-${u.endpoint}-${u.status_class}`}>
            <Td>{u.day}</Td>
            <Td className="font-mono text-xs">{u.endpoint}</Td>
            <Td>{u.status_class}</Td>
            <Td className="tabular-nums">{u.requests.toLocaleString()}</Td>
            <Td className="tabular-nums">{Math.round(u.total_latency_ms / u.requests)} ms</Td>
          </tr>
        ))}
      </Table>
    </div>
  );
}

export default function ApiKeysPage() {
  const queryClient = useQueryClient();
  const [secret, setSecret] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }) });
  const keys = useQuery({ queryKey: KEY, queryFn: () => api<ApiKey[]>("/api-keys") });
  const action = useMutation({
    mutationFn: ({ id, kind }: { id: string; kind: "revoke" | "rotate" }) =>
      api<{ api_key?: string }>(`/api-keys/${id}/${kind}`, { method: "POST" }),
    onSuccess: (data) => {
      if (data.api_key) setSecret(data.api_key);
      return queryClient.invalidateQueries({ queryKey: KEY });
    },
  });
  const orgName = new Map(orgs.data?.map((o) => [o.id, o.name]));

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex items-baseline justify-between">
        <h1 className="text-xl font-semibold text-slate-900">{tr("API management")}</h1>
        <a href="/api/public/docs" className="text-sm font-medium text-emerald-700 hover:underline" target="_blank" rel="noreferrer">
          {tr("EduAPI documentation")}
        </a>
      </div>
      <Card>
        <CardHeader
          title={tr("API keys")}
          description={tr("Keys read aggregates of one organization and one data kind. Cells under 20 learners are excluded and counts rounded to 5. Rotation keeps the old key working for 24 hours.")}
        />
        {secret ? <IssuedSecret secret={secret} onDone={() => setSecret(null)} /> : null}
        <CreateKey organizations={orgs.data ?? []} onIssued={setSecret} />
        {keys.error ? (
          <div className="p-5">
            <Alert>{(keys.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Key", "Organization", "Scopes", "Limit", "Status", "Last used", "Expires", ""]}>
            {keys.data?.length === 0 ? <EmptyRow colSpan={8}>{tr("No API keys.")}</EmptyRow> : null}
            {keys.data?.flatMap((k) => {
              const state = keyState(k);
              const rows = [
                <tr key={k.id}>
                  <Td>
                    <p className="font-medium text-slate-900">
                      {k.name} {k.is_synthetic ? <SyntheticBadge /> : null}
                    </p>
                    <p className="font-mono text-xs text-slate-500">
                      ei_{k.is_synthetic ? "syn" : "live"}_{k.prefix}_…
                    </p>
                  </Td>
                  <Td>{orgName.get(k.organization_id) ?? "—"}</Td>
                  <Td className="font-mono text-xs">{k.scopes.join(", ")}</Td>
                  <Td className="tabular-nums">{k.rate_limit_per_minute}/min</Td>
                  <Td>
                    <Badge tone={state.tone}>{state.label}</Badge>
                  </Td>
                  <Td className="whitespace-nowrap">{formatDate(k.last_used_at)}</Td>
                  <Td className="whitespace-nowrap">{formatDate(k.expires_at)}</Td>
                  <Td className="whitespace-nowrap text-right">
                    <span className="inline-flex gap-2">
                      <Button variant="ghost" onClick={() => setOpen(open === k.id ? null : k.id)}>
                        {tr("Usage")}
                      </Button>
                      {!k.revoked_at ? (
                        <>
                          <Button variant="secondary" onClick={() => action.mutate({ id: k.id, kind: "rotate" })}>
                            {tr("Rotate")}
                          </Button>
                          <Button variant="danger" onClick={() => action.mutate({ id: k.id, kind: "revoke" })}>
                            {tr("Revoke")}
                          </Button>
                        </>
                      ) : null}
                    </span>
                  </Td>
                </tr>,
              ];
              if (open === k.id) {
                rows.push(
                  <tr key={`${k.id}-usage`}>
                    <td colSpan={8} className="p-0">
                      <UsagePanel keyId={k.id} />
                    </td>
                  </tr>,
                );
              }
              return rows;
            })}
          </Table>
        )}
        {action.error ? (
          <div className="p-5">
            <Alert>{(action.error as ApiError).message}</Alert>
          </div>
        ) : null}
      </Card>
    </div>
  );
}
