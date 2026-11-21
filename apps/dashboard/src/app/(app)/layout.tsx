import { Suspense, type ReactNode } from "react";
import { AppShell } from "@/components/app-shell";
import { tr } from "@/lib/i18n";

// The shell reads the URL (active nav item) and the session on the client, so it renders
// inside Suspense; the static fallback is what gets prerendered.
export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense fallback={<div className="p-8 text-sm text-slate-500">{tr("Loading…")}</div>}>
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
