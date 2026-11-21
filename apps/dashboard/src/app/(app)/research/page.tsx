"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { detailHref } from "@/lib/routes";
import { useState, type FormEvent } from "react";
import { Alert, Button, Card, CardHeader, EmptyRow, Input, Label, Select, SyntheticBadge, Table, Td, Textarea } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import type { Project } from "@/lib/research";
import { can, formatDate, useMe } from "@/lib/session";
import type { Organization } from "@/lib/types";
import { tr } from "@/lib/i18n";

interface Catalog {
  dataset: string;
  description: string;
  tables: Record<string, { columns: string; meaning: string }[]>;
  approved_versions: { id: string; version: number; rows: number; quality_score: number; approved_at: string | null }[];
}

const KEY = ["research-projects"] as const;

function NewProject({ organizations }: { organizations: Organization[] }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({ organization_id: "", synthetic: "true", title: "", research_question: "" });
  const create = useMutation({
    mutationFn: () =>
      api<Project>("/research/projects", {
        method: "POST",
        body: {
          organization_id: form.organization_id || organizations[0]?.id,
          synthetic: form.synthetic === "true",
          title: form.title,
          research_question: form.research_question,
        },
      }),
    onSuccess: () => {
      setForm((f) => ({ ...f, title: "", research_question: "" }));
      return queryClient.invalidateQueries({ queryKey: KEY });
    },
  });
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [key]: e.target.value }));

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="grid grid-cols-1 gap-3 border-b border-slate-200 px-5 py-4 md:grid-cols-4">
      <div>
        <Label htmlFor="r-org">{tr("Organization")}</Label>
        <Select id="r-org" value={form.organization_id} onChange={set("organization_id")}>
          {organizations.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </Select>
      </div>
      <div>
        <Label htmlFor="r-data">{tr("Data")}</Label>
        <Select id="r-data" value={form.synthetic} onChange={set("synthetic")}>
          <option value="true">{tr("Synthetic")}</option>
          <option value="false">{tr("Real")}</option>
        </Select>
      </div>
      <div className="md:col-span-2">
        <Label htmlFor="r-title">{tr("Title")}</Label>
        <Input id="r-title" value={form.title} onChange={set("title")} minLength={3} required />
      </div>
      <div className="md:col-span-4">
        <Label htmlFor="r-question">{tr("Research question")}</Label>
        <Textarea id="r-question" rows={2} value={form.research_question} onChange={set("research_question")} minLength={10} required />
      </div>
      <div>
        <Button type="submit" disabled={create.isPending}>
          {tr("Create project")}
        </Button>
      </div>
      {create.error ? (
        <div className="md:col-span-4">
          <Alert>{(create.error as ApiError).message}</Alert>
        </div>
      ) : null}
    </form>
  );
}

export default function ResearchPage() {
  const { data: me } = useMe();
  const orgs = useQuery({ queryKey: ["organizations"], queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }) });
  const projects = useQuery({ queryKey: KEY, queryFn: () => api<Project[]>("/research/projects") });
  const [catalogOrg, setCatalogOrg] = useState("");
  const [catalogSynthetic, setCatalogSynthetic] = useState("true");
  const catalogOrgId = catalogOrg || orgs.data?.[0]?.id;
  const catalog = useQuery({
    queryKey: ["research-catalog", catalogOrgId, catalogSynthetic],
    queryFn: () => api<Catalog>("/research/catalog", { query: { organization_id: catalogOrgId, synthetic: catalogSynthetic } }),
    enabled: !!catalogOrgId,
  });
  const orgName = new Map(orgs.data?.map((o) => [o.id, o.name]));

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Research workspace")}</h1>
      <Card>
        <CardHeader title={tr("Projects")} description={tr("Analyses are pinned to approved dataset versions and can be re-run to prove they reproduce.")} />
        {can(me, "dataset:export:request") ? <NewProject organizations={orgs.data ?? []} /> : null}
        <Table head={["Project", "Organization", "Created"]}>
          {projects.data?.length === 0 ? <EmptyRow colSpan={3}>{tr("No research projects yet.")}</EmptyRow> : null}
          {projects.data?.map((p) => (
            <tr key={p.id}>
              <Td>
                <Link href={detailHref("/research", p.id)} className="font-medium text-emerald-700 hover:underline">
                  {p.title}
                </Link>{" "}
                {p.is_synthetic ? <SyntheticBadge /> : null}
                <p className="mt-0.5 text-xs text-slate-500">{p.research_question}</p>
              </Td>
              <Td>{orgName.get(p.organization_id) ?? "—"}</Td>
              <Td className="whitespace-nowrap">{formatDate(p.created_at)}</Td>
            </tr>
          ))}
        </Table>
        {projects.error ? (
          <div className="p-5">
            <Alert>{(projects.error as ApiError).message}</Alert>
          </div>
        ) : null}
      </Card>

      <Card>
        <CardHeader title={tr("Dataset catalog")} description={catalog.data?.description} />
        <div className="flex gap-3 border-b border-slate-200 px-5 py-3">
          <div className="w-56">
            <Label htmlFor="c-org">{tr("Organization")}</Label>
            <Select id="c-org" value={catalogOrgId ?? ""} onChange={(e) => setCatalogOrg(e.target.value)}>
              {orgs.data?.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="w-32">
            <Label htmlFor="c-data">{tr("Data")}</Label>
            <Select id="c-data" value={catalogSynthetic} onChange={(e) => setCatalogSynthetic(e.target.value)}>
              <option value="true">{tr("Synthetic")}</option>
              <option value="false">{tr("Real")}</option>
            </Select>
          </div>
        </div>
        {catalog.error ? (
          <div className="p-5">
            <Alert>{(catalog.error as ApiError).message}</Alert>
          </div>
        ) : null}
        {catalog.data ? (
          <div className="grid grid-cols-1 gap-6 px-5 py-4 lg:grid-cols-2">
            <div>
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500">{tr("Approved versions")}</p>
              <Table head={["Version", "Cells", "Quality", "Approved"]}>
                {catalog.data.approved_versions.length === 0 ? <EmptyRow colSpan={4}>{tr("None approved yet.")}</EmptyRow> : null}
                {catalog.data.approved_versions.map((v) => (
                  <tr key={v.id}>
                    <Td>v{v.version}</Td>
                    <Td className="tabular-nums">{v.rows.toLocaleString()}</Td>
                    <Td className="tabular-nums">{v.quality_score.toFixed(1)}%</Td>
                    <Td>{formatDate(v.approved_at)}</Td>
                  </tr>
                ))}
              </Table>
            </div>
            <div className="space-y-3">
              {Object.entries(catalog.data.tables).map(([table, columns]) => (
                <div key={table}>
                  <p className="font-mono text-xs font-semibold text-slate-800">{table}</p>
                  <ul className="mt-1 space-y-0.5 text-xs text-slate-600">
                    {columns.map((c) => (
                      <li key={c.columns}>
                        <span className="font-mono">{c.columns}</span> — {c.meaning}
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        ) : null}
      </Card>
    </div>
  );
}
