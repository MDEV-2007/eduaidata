"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Alert, Badge, Button, Card, CardHeader, EmptyRow, Input, Label, Select, Table, Td } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { formatDate, formatRole } from "@/lib/session";
import { ROLES, type Organization, type Role, type User } from "@/lib/types";
import { tr } from "@/lib/i18n";

const KEY = ["users"] as const;

function CreateUser({ organizations }: { organizations: Organization[] }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({
    email: "",
    display_name: "",
    password: "",
    role: "data_analyst" as Role,
    organization_id: "",
  });
  const create = useMutation({
    mutationFn: () =>
      api<User>("/users", {
        method: "POST",
        body: { ...form, organization_id: form.organization_id || null },
      }),
    onSuccess: () => {
      setForm((f) => ({ ...f, email: "", display_name: "", password: "" }));
      return queryClient.invalidateQueries({ queryKey: KEY });
    },
  });

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate();
  }

  const set = (key: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  return (
    <form onSubmit={onSubmit} className="grid grid-cols-1 gap-3 border-b border-slate-200 px-5 py-4 md:grid-cols-3">
      <div>
        <Label htmlFor="u-email">{tr("Email")}</Label>
        <Input id="u-email" type="email" value={form.email} onChange={set("email")} required />
      </div>
      <div>
        <Label htmlFor="u-name">{tr("Display name")}</Label>
        <Input id="u-name" value={form.display_name} onChange={set("display_name")} required />
      </div>
      <div>
        <Label htmlFor="u-password">Initial password (min 12)</Label>
        <Input
          id="u-password"
          type="password"
          autoComplete="new-password"
          minLength={12}
          value={form.password}
          onChange={set("password")}
          required
        />
      </div>
      <div>
        <Label htmlFor="u-role">{tr("Role")}</Label>
        <Select id="u-role" value={form.role} onChange={set("role")}>
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {formatRole(r)}
            </option>
          ))}
        </Select>
      </div>
      <div>
        <Label htmlFor="u-org">{tr("Organization")}</Label>
        <Select id="u-org" value={form.organization_id} onChange={set("organization_id")}>
          <option value="">{tr("Platform-wide")}</option>
          {organizations.map((o) => (
            <option key={o.id} value={o.id}>
              {o.name}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex items-end">
        <Button type="submit" disabled={create.isPending}>
          {tr("Create user")}
        </Button>
      </div>
      {create.error ? (
        <div className="md:col-span-3">
          <Alert>{(create.error as ApiError).message}</Alert>
        </div>
      ) : null}
    </form>
  );
}

export default function UsersPage() {
  const orgs = useQuery({
    queryKey: ["organizations"],
    queryFn: () => api<Organization[]>("/organizations", { query: { limit: 200 } }),
  });
  const users = useQuery({
    queryKey: KEY,
    queryFn: () => api<User[]>("/users", { query: { limit: 200 } }),
  });
  const orgName = new Map(orgs.data?.map((o) => [o.id, o.name]));

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">Users &amp; Roles</h1>
      <Card>
        <CardHeader title={tr("Users")} description={tr("Operator accounts you can manage. Learners never have accounts here.")} />
        <CreateUser organizations={orgs.data ?? []} />
        {users.error ? (
          <div className="p-5">
            <Alert>{(users.error as ApiError).message}</Alert>
          </div>
        ) : (
          <Table head={["User", "Roles", "MFA", "Status", tr("Last sign-in")]}>
            {users.isPending ? <EmptyRow colSpan={5}>{tr("Loading…")}</EmptyRow> : null}
            {users.data && users.data.length === 0 ? <EmptyRow colSpan={5}>{tr("No users.")}</EmptyRow> : null}
            {users.data?.map((u) => (
              <tr key={u.id}>
                <Td>
                  <p className="font-medium text-slate-900">{u.display_name}</p>
                  <p className="text-xs text-slate-500">{u.email}</p>
                </Td>
                <Td>
                  <div className="flex flex-wrap gap-1">
                    {u.role_assignments.map((g) => (
                      <Badge key={g.id}>
                        {formatRole(g.role)} · {g.organization_id ? (orgName.get(g.organization_id) ?? "org") : "platform"}
                      </Badge>
                    ))}
                  </div>
                </Td>
                <Td>{u.mfa_enabled ? <Badge tone="success">{tr("On")}</Badge> : <Badge tone="warning">{tr("Off")}</Badge>}</Td>
                <Td>{u.is_active ? <Badge tone="success">{tr("Active")}</Badge> : <Badge>{tr("Disabled")}</Badge>}</Td>
                <Td>{formatDate(u.last_login_at)}</Td>
              </tr>
            ))}
          </Table>
        )}
      </Card>
    </div>
  );
}
