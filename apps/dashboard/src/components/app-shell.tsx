"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { Button, cn } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { IS_DESKTOP } from "@/lib/routes";
import { can, formatRole, useMe } from "@/lib/session";
import { tr } from "@/lib/i18n";

interface NavItem {
  href: string;
  label: string;
  permission?: string;
}

const NAV: { section: string | null; items: NavItem[] }[] = [
  {
    section: null,
    items: [
      // Desktop build: back to the dark workstation from the platform console.
      ...(IS_DESKTOP ? [{ href: "/desktop/", label: tr("← Workstation") }] : []),
      { href: "/", label: tr("Overview") },
    ],
  },
  {
    section: "Analytics",
    items: [
      { href: "/analytics", label: tr("Education Overview"), permission: "gold:read" },
      { href: "/analytics/subjects", label: tr("Subjects"), permission: "gold:read" },
      { href: "/analytics/topics", label: tr("Topics"), permission: "gold:read" },
      { href: "/analytics/assessments", label: tr("Assessments"), permission: "gold:read" },
      { href: "/analytics/questions", label: tr("Questions"), permission: "gold:read" },
      { href: "/analytics/assistant", label: tr("Analytics Assistant"), permission: "gold:read" },
    ],
  },
  {
    section: "AI & ML",
    items: [{ href: "/ml", label: tr("Models"), permission: "gold:read" }],
  },
  {
    section: "Research",
    items: [
      { href: "/research", label: tr("Workspace"), permission: "gold:read" },
      { href: "/research/exports", label: tr("Export requests"), permission: "gold:read" },
    ],
  },
  {
    section: tr("Data Platform"),
    items: [
      { href: "/sources", label: tr("Sources"), permission: "source:manage" },
      { href: "/imports", label: tr("Ingestion"), permission: "ingestion:run" },
      { href: "/datasets", label: tr("Datasets"), permission: "gold:read" },
    ],
  },
  {
    section: "API",
    items: [{ href: "/api-keys", label: tr("API management"), permission: "apikey:manage" }],
  },
  {
    section: "Administration",
    items: [
      { href: "/organizations", label: tr("Organizations"), permission: "org:read" },
      { href: "/users", label: tr("Users & Roles"), permission: "user:manage" },
      { href: "/audit", label: tr("Audit Logs"), permission: "audit:read" },
      { href: "/operations/storage", label: tr("Backups & Storage"), permission: "audit:read" },
    ],
  },
];

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const queryClient = useQueryClient();
  const { data: me, error, isPending } = useMe();

  const unauthenticated = error instanceof ApiError && error.status === 401;
  useEffect(() => {
    if (unauthenticated) router.replace("/login");
  }, [unauthenticated, router]);

  async function logout() {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      queryClient.clear();
      router.replace("/login");
    }
  }

  if (isPending || unauthenticated) {
    return <div className="p-8 text-sm text-slate-500">{tr("Loading…")}</div>;
  }
  if (!me) {
    return <div className="p-8 text-sm text-red-600">{tr("Unable to load your session. Try again later.")}</div>;
  }

  const roles = [...new Set(me.user.role_assignments.map((g) => formatRole(g.role)))];

  return (
    <div className="flex min-h-screen">
      <aside className="flex w-60 shrink-0 flex-col bg-navy-950 text-slate-300">
        <div className="px-5 py-5">
          <p className="text-sm font-semibold text-white">EduIntelligence</p>
          <p className="text-[11px] text-slate-500">Data &amp; AI Platform</p>
        </div>
        <nav className="flex-1 space-y-5 px-3" aria-label={tr("Main")}>
          {NAV.map((group) => {
            const items = group.items.filter((i) => !i.permission || can(me, i.permission));
            if (items.length === 0) return null;
            return (
              <div key={group.section ?? "root"}>
                {group.section ? (
                  <p className="mb-1 px-2 text-[11px] font-medium uppercase tracking-wider text-slate-500">
                    {group.section}
                  </p>
                ) : null}
                {items.map((item) => {
                  const active =
                    item.href === "/desktop/"
                      ? false
                      : item.href === "/" || item.href === "/analytics" || item.href === "/research"
                      ? pathname === item.href
                      : pathname.startsWith(item.href);
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "block rounded-md px-2 py-1.5 text-sm",
                        active ? "bg-navy-800 text-white" : "hover:bg-navy-900 hover:text-white",
                      )}
                    >
                      {item.label}
                    </Link>
                  );
                })}
              </div>
            );
          })}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-end gap-4 border-b border-slate-200 bg-white px-6">
          <div className="text-right">
            <p className="text-sm font-medium text-slate-900">{me.user.display_name}</p>
            <p className="text-xs text-slate-500">{roles.join(", ") || tr("No roles")}</p>
          </div>
          <Button variant="secondary" onClick={logout}>
            {tr("Sign out")}
          </Button>
        </header>
        <main className="flex-1 p-6">{children}</main>
      </div>
    </div>
  );
}
