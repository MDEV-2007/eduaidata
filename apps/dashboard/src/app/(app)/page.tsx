"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Alert, Badge, Button, Card, CardHeader, Input, Label } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { ME_KEY, formatDate, formatRole, useMe } from "@/lib/session";
import { tr } from "@/lib/i18n";

function MfaEnrollment() {
  const queryClient = useQueryClient();
  const [uri, setUri] = useState<string | null>(null);
  const [otp, setOtp] = useState("");

  const setup = useMutation({
    mutationFn: () => api<{ provisioning_uri: string }>("/auth/mfa/setup", { method: "POST" }),
    onSuccess: (data) => setUri(data.provisioning_uri),
  });
  const enable = useMutation({
    mutationFn: () => api("/auth/mfa/enable", { method: "POST", body: { otp } }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ME_KEY }),
  });
  const secret = uri ? new URL(uri).searchParams.get("secret") : null;
  const error = (setup.error ?? enable.error) as ApiError | null;

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    enable.mutate();
  }

  return (
    <Card className="border-amber-300">
      <CardHeader
        title={tr("Two-factor authentication required")}
        description={tr("Your role has privileged access. Its permissions stay disabled until you enroll an authenticator app.")}
      />
      <div className="space-y-4 px-5 py-4">
        {!uri ? (
          <Button onClick={() => setup.mutate()} disabled={setup.isPending}>
            {tr("Start enrollment")}
          </Button>
        ) : (
          <form onSubmit={onSubmit} className="space-y-3">
            <p className="text-sm text-slate-700">
              {tr("Add this key to your authenticator app (TOTP, 6 digits, 30 seconds), then enter the code it shows.")}
            </p>
            <code className="block break-all rounded bg-slate-100 px-3 py-2 font-mono text-sm">{secret}</code>
            <div className="max-w-xs">
              <Label htmlFor="mfa-otp">{tr("Code")}</Label>
              <Input
                id="mfa-otp"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={8}
                value={otp}
                onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))}
              />
            </div>
            <Button type="submit" disabled={enable.isPending || otp.length < 6}>
              {tr("Enable")}
            </Button>
          </form>
        )}
        {error ? <Alert>{error.message}</Alert> : null}
      </div>
    </Card>
  );
}

export default function OverviewPage() {
  const { data: me } = useMe();
  if (!me) return null;

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <h1 className="text-xl font-semibold text-slate-900">{tr("Overview")}</h1>
      {me.mfa_enrollment_required ? <MfaEnrollment /> : null}
      <Card>
        <CardHeader title={tr("Your account")} />
        <dl className="grid grid-cols-1 gap-4 px-5 py-4 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-xs text-slate-500">{tr("Email")}</dt>
            <dd className="text-slate-900">{me.user.email}</dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">{tr("Two-factor authentication")}</dt>
            <dd>
              {me.user.mfa_enabled ? <Badge tone="success">{tr("Enabled")}</Badge> : <Badge tone="warning">{tr("Not enabled")}</Badge>}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">{tr("Last sign-in")}</dt>
            <dd className="text-slate-900">{formatDate(me.user.last_login_at)}</dd>
          </div>
          <div>
            <dt className="text-xs text-slate-500">{tr("Roles")}</dt>
            <dd className="flex flex-wrap gap-1">
              {me.user.role_assignments.length === 0 ? "—" : null}
              {me.user.role_assignments.map((g) => (
                <Badge key={g.id}>
                  {formatRole(g.role)}
                  {g.organization_id ? " · org" : " · platform"}
                </Badge>
              ))}
            </dd>
          </div>
        </dl>
      </Card>
      <Card>
        <CardHeader title={tr("Effective permissions")} description={tr("Enforced by the API on every request.")} />
        <div className="flex flex-wrap gap-1.5 px-5 py-4">
          {me.permissions.length === 0 ? (
            <p className="text-sm text-slate-500">{tr("No permissions are active for this session.")}</p>
          ) : (
            me.permissions.map((p) => (
              <code key={p} className="rounded bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
                {p}
              </code>
            ))
          )}
        </div>
      </Card>
    </div>
  );
}
