"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { Alert, Button, Card, Input, Label } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/routes";
import { tr } from "@/lib/i18n";

export default function LoginPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [otp, setOtp] = useState("");
  const [needsOtp, setNeedsOtp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setPending(true);
    try {
      await api("/auth/login", {
        method: "POST",
        body: { email, password, ...(needsOtp ? { otp } : {}) },
      });
      queryClient.clear();
      router.replace(IS_DESKTOP ? "/desktop/" : "/");
    } catch (err) {
      if (err instanceof ApiError && err.code === "mfa_required") {
        setNeedsOtp(true);
      } else {
        setError(err instanceof ApiError ? err.message: tr("Unable to reach the server"));
      }
    } finally {
      setPending(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-navy-950 px-4">
      <div className="w-full max-w-sm">
        <div className="mb-6 text-center">
          <p className="text-lg font-semibold tracking-tight text-white">EduIntelligence</p>
          <p className="text-xs text-slate-400">{tr("Education Data & AI Infrastructure")}</p>
        </div>
        <Card className="p-6">
          <form onSubmit={onSubmit} className="space-y-4" noValidate>
            <div>
              <Label htmlFor="email">{tr("Email")}</Label>
              <Input
                id="email"
                type="email"
                autoComplete="username"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                disabled={needsOtp}
              />
            </div>
            <div>
              <Label htmlFor="password">{tr("Password")}</Label>
              <Input
                id="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={needsOtp}
              />
            </div>
            {needsOtp ? (
              <div>
                <Label htmlFor="otp">{tr("Authenticator code")}</Label>
                <Input
                  id="otp"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]{6,8}"
                  maxLength={8}
                  autoFocus
                  required
                  value={otp}
                  onChange={(e) => setOtp(e.target.value.replace(/\D/g, ""))}
                />
              </div>
            ) : null}
            {error ? <Alert>{error}</Alert> : null}
            <Button type="submit" className="w-full" disabled={pending}>
              {pending ? tr("Signing in…") : needsOtp ? "Verify" : tr("Sign in")}
            </Button>
          </form>
        </Card>
      </div>
    </main>
  );
}
