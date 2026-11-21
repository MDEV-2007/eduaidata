"use client";

/** Start the Docker services / pick the stack folder (Phase 6). Both go through native dialogs in main. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FolderOpen, Play } from "lucide-react";
import { useState } from "react";
import { DButton, Notice } from "@/components/desktop/kit";
import { bridge } from "@/lib/desktop";
import { tr } from "@/lib/i18n";

export function ServicesActions({ onDone }: { onDone?: () => void }) {
  const queryClient = useQueryClient();
  const b = bridge();
  const [note, setNote] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["bridge"] });
    void queryClient.invalidateQueries({ queryKey: ["desktop"] });
    onDone?.();
  };
  const start = useMutation({
    mutationFn: () => b!.ensureStack(),
    onSuccess: (r) => {
      if (!r.cancelled) setNote({ tone: r.ok ? "ok" : "bad", text: r.message ?? (r.ok ? tr("Done.") : tr("Failed.")) });
      refresh();
    },
  });
  const choose = useMutation({
    mutationFn: () => b!.chooseStackFolder(),
    onSuccess: (r) => {
      if (!r.cancelled) setNote(r.ok ? { tone: "ok", text: `Stack folder set: ${r.stackDir}` } : { tone: "bad", text: r.error ?? tr("Failed.") });
      refresh();
    },
  });
  if (!b) return null;
  const busy = start.isPending || choose.isPending;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <DButton variant="primary" disabled={busy} onClick={() => start.mutate()}>
          <Play className="size-3.5" /> {start.isPending ? tr("Starting services…") : tr("Start services")}
        </DButton>
        <DButton disabled={busy} onClick={() => choose.mutate()}>
          <FolderOpen className="size-3.5" /> {tr("Choose stack folder…")}
        </DButton>
      </div>
      {note ? <Notice tone={note.tone}>{note.text}</Notice> : null}
    </div>
  );
}
