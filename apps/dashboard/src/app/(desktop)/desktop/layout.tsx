import { Suspense, type ReactNode } from "react";
import { DesktopShell } from "@/components/desktop/shell";
import { tr } from "@/lib/i18n";

// Desktop workstation pages (docs/DESKTOP_ARCHITECTURE.md §9). Dark-first; the shell reads
// the session on the client, so it renders inside Suspense like the platform console.
export default function DesktopLayout({ children }: { children: ReactNode }) {
  return (
    <div className="dark min-h-screen bg-zinc-950 text-zinc-200 [color-scheme:dark]">
      <Suspense fallback={<div className="p-8 text-sm text-zinc-500">{tr("Loading…")}</div>}>
        <DesktopShell>{children}</DesktopShell>
      </Suspense>
    </div>
  );
}
