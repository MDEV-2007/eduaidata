"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  BrainCircuit,
  Database,
  FileText,
  LayoutDashboard,
  LogOut,
  RefreshCw,
  Settings,
  SquareArrowOutUpRight,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { cn } from "@/components/ui";
import { ConnectionBanner, ConnectionScreen } from "@/components/desktop/connection";
import { Dot, Notice, type Tone } from "@/components/desktop/kit";
import { ApiError, api } from "@/lib/api";
import { isConnectivityError } from "@/lib/connection";
import { useDesktopStatus } from "@/lib/desktop";
import { formatRole, useMe } from "@/lib/session";

const NAV = [
  { href: "/desktop/", label: "Overview", icon: LayoutDashboard },
  { href: "/desktop/data/", label: "Data Center", icon: Database },
  { href: "/desktop/sync/", label: "Synchronization", icon: RefreshCw },
  { href: "/desktop/ml/", label: "ML Studio", icon: BrainCircuit },
  { href: "/desktop/analytics/", label: "Analytics", icon: BarChart3 },
  { href: "/desktop/system/", label: "System Monitor", icon: Activity },
  { href: "/desktop/logs/", label: "Logs", icon: FileText },
  { href: "/desktop/settings/", label: "Settings", icon: Settings },
] as const;

function normalize(path: string): string {
  return path.endsWith("/") ? path : `${path}/`;
}

function WorkerBadge() {
  const status = useDesktopStatus();
  const state = status.data?.worker.state;
  const tone: Tone = status.error
    ? "bad"
    : state === "running"
      ? "ok"
      : state === "unresponsive"
        ? "bad"
        : state === "stopped"
          ? "warn"
          : "idle";
  const label = status.error
    ? isConnectivityError(status.error)
      ? "Reconnecting…"
      : "API error"
    : state ? `Worker ${state}` : "Checking…";
  return (
    <span className="inline-flex items-center gap-2 text-xs text-zinc-400">
      <Dot tone={tone} />
      {label}
    </span>
  );
}

export function DesktopShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = normalize(usePathname());
  const queryClient = useQueryClient();
  const { data: me, error, isPending, errorUpdateCount, refetch } = useMe();
  const unauthenticated = error instanceof ApiError && error.status === 401;

  useEffect(() => {
    if (unauthenticated) router.replace("/login/");
  }, [unauthenticated, router]);

  async function logout() {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      queryClient.clear();
      router.replace("/login/");
    }
  }

  // A refetch of a query without data goes back to "pending"; once it has failed, keep the
  // connection screen (and its reconnect loop) mounted instead of flashing "Loading".
  if (unauthenticated || (isPending && errorUpdateCount === 0)) {
    return <div className="p-8 text-sm text-zinc-500">Loading…</div>;
  }
  if (!me) {
    return <ConnectionScreen error={error} retry={refetch} />;
  }

  const roles = [...new Set(me.user.role_assignments.map((g) => formatRole(g.role)))];

  return (
    <div className="flex h-screen overflow-hidden">
      <aside className="flex w-56 shrink-0 flex-col border-r border-white/[0.06] bg-zinc-950">
        <div className="px-4 pb-4 pt-5">
          <p className="text-sm font-semibold tracking-tight text-zinc-50">EduIntelligence</p>
          <p className="text-[11px] text-zinc-500">Intelligence Workstation</p>
        </div>
        <nav className="flex-1 space-y-0.5 px-2" aria-label="Workstation">
          {NAV.map(({ href, label, icon: Icon }) => {
            const active = href === "/desktop/" ? pathname === href : pathname.startsWith(href);
            return (
              <Link
                key={href}
                href={href}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm transition-colors",
                  active
                    ? "bg-white/[0.07] text-zinc-50"
                    : "text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200",
                )}
              >
                <Icon className={cn("size-4", active ? "text-emerald-400" : "text-zinc-500")} />
                {label}
              </Link>
            );
          })}
          <div className="pt-4">
            <Link
              href="/"
              className="flex items-center gap-2.5 rounded-md px-2.5 py-1.5 text-sm text-zinc-500 hover:bg-white/[0.04] hover:text-zinc-300"
            >
              <SquareArrowOutUpRight className="size-4" />
              Platform console
            </Link>
          </div>
        </nav>
        <div className="border-t border-white/[0.06] px-4 py-3">
          <WorkerBadge />
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center justify-end gap-4 border-b border-white/[0.06] px-6">
          <div className="text-right leading-tight">
            <p className="text-sm text-zinc-200">{me.user.display_name}</p>
            <p className="text-[11px] text-zinc-500">{roles.join(", ") || "No roles"}</p>
          </div>
          <button
            type="button"
            onClick={logout}
            className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-zinc-400 hover:bg-white/[0.05] hover:text-zinc-200"
          >
            <LogOut className="size-3.5" />
            Sign out
          </button>
        </header>
        <main className="flex-1 overflow-y-auto px-6 py-6">
          <ConnectionBanner />
          {me.mfa_enrollment_required ? (
            <div className="mb-4">
              <Notice tone="warn">
                Your role has privileged access, so its permissions stay disabled until you enroll an
                authenticator app.{" "}
                <Link href="/" className="underline">
                  Enroll in the platform console
                </Link>
              </Notice>
            </div>
          ) : null}
          {children}
        </main>
      </div>
    </div>
  );
}
