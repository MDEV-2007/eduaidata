"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Input, Label, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { can, formatDate, useMe } from "@/lib/session";
import type { Organization } from "@/lib/types";
import { tr } from "@/lib/i18n";

const KEY = ["organizations"] as const;

function CreateOrganization() {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const create = useMutation({
    mutationFn: () => api<Organization>("/organizations", { method: "POST", body: { name, slug } }),
    onSuccess: () => {
      setName("");
      setSlug("");
      return queryClient.invalidateQueries({ queryKey: KEY });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate();
  }

  return (
    <form onSubmit={onSubmit} className="flex flex-wrap items-end gap-3 border-b border-slate-200 px-5 py-4">
      <div className="w-64">
        <Label htmlFor="org-name">{tr("Name")}</Label>
        <Input id="org-name" value={name} onChange={(e) => setName(e.target.value)} required minLength={2} />
      </div>
      <div className="w-48">
        <Label htmlFor="org-slug">{tr("Slug")}</Label>
        <Input
          id="org-slug"
          value={slug}
          onChange={(e) => setSlug(e.target.value.toLowerCase())}
          pattern="[a-z0-9][a-z0-9\-]{1,62}"
          required
        />
      </div>
      <Button type="submit" disabled={create.isPending}>
        {tr("Create")}
      </Button>
      {create.error ? (
        <div className="w-full">
          <Alert>{(create.error as ApiError).message}</Alert>
        </div>
      ) : null}
    </form>
  );
}

export default function OrganizationsPage() {
  const { data: me } = useMe();
  const { data, error, isPending } = useQuery({
    queryKey: KEY,
    queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }),
  });

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Organizations")}</h1>
      <Card>
        <CardHeader title={tr("Tenants")} description={tr("Organizations visible to you.")} />
        {can(me, "org:manage") ? <CreateOrganization /> : null}
        {error ? (
          <div className="p-5">
            <Alert>{(error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["Name", "Slug", "Status", "Created"]}>
            {isPending ? <EmptyRow colSpan={4}>{tr("Loading…")}</EmptyRow> : null}
            {data && data.length === 0 ? <EmptyRow colSpan={4}>{tr("No organizations yet.")}</EmptyRow> : null}
            {data?.map((org) => (
              <tr key={org.id}>
                <Td className="font-medium text-slate-900">{org.name}</Td>
                <Td className="font-mono text-xs">{org.slug}</Td>
                <Td>{org.is_active ? <Badge tone="success">{tr("Active")}</Badge> : <Badge>{tr("Inactive")}</Badge>}</Td>
                <Td>{formatDate(org.created_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </div>
  );
}
