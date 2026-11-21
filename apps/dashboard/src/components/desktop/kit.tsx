"use client";

/** Dark workstation UI primitives for the desktop pages. */
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "@/components/ui";
import { ApiError } from "@/lib/api";
import { isConnectivityError } from "@/lib/connection";
import { tr } from "@/lib/i18n";

export type Tone = "ok" | "warn" | "bad" | "idle" | "info";

const DOT: Record<Tone, string> = {
  ok: "bg-emerald-400 shadow-[0_0_8px] shadow-emerald-400/60",
  warn: "bg-amber-400 shadow-[0_0_8px] shadow-amber-400/50",
  bad: "bg-rose-500 shadow-[0_0_8px] shadow-rose-500/60",
  idle: "bg-zinc-500",
  info: "bg-sky-400 shadow-[0_0_8px] shadow-sky-400/50",
};

const TEXT: Record<Tone, string> = {
  ok: "text-emerald-300",
  warn: "text-amber-300",
  bad: "text-rose-300",
  idle: "text-zinc-400",
  info: "text-sky-300",
};

export function Dot({ tone }: { tone: Tone }) {
  return <span aria-hidden className={cn("inline-block size-2 shrink-0 rounded-full", DOT[tone])} />;
}

export function StatusText({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span className={cn("inline-flex items-center gap-2 text-sm", TEXT[tone])}>
      <Dot tone={tone} />
      {children}
    </span>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
}: {
  title: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="mb-6 flex items-end justify-between gap-4">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-zinc-50">{title}</h1>
        {subtitle ? <p className="mt-1 text-sm text-zinc-400">{subtitle}</p> : null}
      </div>
      {actions ? <div className="flex items-center gap-2">{actions}</div> : null}
    </div>
  );
}

export function Panel({
  title,
  icon,
  action,
  className,
  children,
}: {
  title?: string;
  icon?: ReactNode;
  action?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section
      className={cn(
        "rounded-lg border border-white/[0.07] bg-zinc-900/60 backdrop-blur-sm",
        className,
      )}
    >
      {title ? (
        <header className="flex items-center justify-between gap-2 border-b border-white/[0.06] px-4 py-2.5">
          <h2 className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.08em] text-zinc-400">
            {icon}
            {title}
          </h2>
          {action}
        </header>
      ) : null}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Stat({
  label,
  value,
  hint,
  tone,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  tone?: Tone;
}) {
  return (
    <div className="min-w-0">
      <p className="text-[11px] font-medium uppercase tracking-[0.08em] text-zinc-500">{label}</p>
      <p
        className={cn(
          "mt-1 truncate font-mono text-[15px] tabular-nums text-zinc-100",
          tone ? TEXT[tone] : null,
        )}
      >
        {value}
      </p>
      {hint ? <p className="mt-0.5 truncate text-xs text-zinc-500">{hint}</p> : null}
    </div>
  );
}

export function KeyValues({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(120px,40%)_1fr] gap-x-4 gap-y-2 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-zinc-500">{k}</dt>
          <dd className="min-w-0 truncate text-zinc-200">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function DTable({ head, children, empty }: { head: string[]; children: ReactNode; empty?: string }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-white/[0.06] text-[11px] uppercase tracking-[0.08em] text-zinc-500">
            {head.map((h) => (
              <th key={h} className="px-3 py-2 font-medium first:pl-0 last:pr-0">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-white/[0.04] text-zinc-300">{children}</tbody>
      </table>
      {empty ? <p className="py-6 text-center text-sm text-zinc-500">{empty}</p> : null}
    </div>
  );
}

export function DTd({ className, children }: { className?: string; children: ReactNode }) {
  return <td className={cn("px-3 py-2 align-top first:pl-0 last:pr-0", className)}>{children}</td>;
}

export function Pill({ tone = "idle", children }: { tone?: Tone; children: ReactNode }) {
  const styles: Record<Tone, string> = {
    ok: "border-emerald-400/20 bg-emerald-400/10 text-emerald-300",
    warn: "border-amber-400/20 bg-amber-400/10 text-amber-300",
    bad: "border-rose-400/25 bg-rose-500/10 text-rose-300",
    idle: "border-white/10 bg-white/[0.04] text-zinc-300",
    info: "border-sky-400/20 bg-sky-400/10 text-sky-300",
  };
  return (
    <span className={cn("inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-medium", styles[tone])}>
      {children}
    </span>
  );
}

export function DButton({
  variant = "secondary",
  className,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "danger" }) {
  const styles = {
    primary: "bg-emerald-500 text-zinc-950 hover:bg-emerald-400",
    secondary: "border border-white/10 bg-white/[0.04] text-zinc-200 hover:bg-white/[0.08]",
    danger: "border border-rose-400/30 bg-rose-500/10 text-rose-200 hover:bg-rose-500/20",
  }[variant];
  return (
    <button
      type="button"
      className={cn(
        "inline-flex h-8 items-center gap-1.5 rounded-md px-3 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40",
        styles,
        className,
      )}
      {...props}
    />
  );
}

export function Notice({ tone = "info", children }: { tone?: Tone; children: ReactNode }) {
  const styles: Record<Tone, string> = {
    ok: "border-emerald-400/20 bg-emerald-400/[0.06] text-emerald-200",
    warn: "border-amber-400/25 bg-amber-400/[0.07] text-amber-100",
    bad: "border-rose-400/30 bg-rose-500/[0.08] text-rose-100",
    idle: "border-white/10 bg-white/[0.03] text-zinc-300",
    info: "border-sky-400/20 bg-sky-400/[0.06] text-sky-100",
  };
  return <div className={cn("rounded-md border px-3 py-2 text-sm", styles[tone])}>{children}</div>;
}

/** Loading / error states for a query, shown in place of its content. */
export function QueryState({ isPending, error }: { isPending: boolean; error: unknown }) {
  if (isPending) return <p className="text-sm text-zinc-500">{tr("Loading…")}</p>;
  if (error && isConnectivityError(error)) {
    return <Notice tone="idle">{tr("Waiting for the local API to come back…")}</Notice>;
  }
  if (error) {
    const message =
      error instanceof ApiError
        ? error.status === 403
          ? tr("Your role cannot view this.")
          : error.message: tr("The local API did not answer.");
    return <Notice tone="bad">{message}</Notice>;
  }
  return null;
}

export function runTone(status: string): Tone {
  switch (status) {
    case "succeeded":
      return "ok";
    case "running":
    case "queued":
      return "info";
    case "failed":
      return "bad";
    case "blocked":
    case "interrupted":
      return "warn";
    default:
      return "idle";
  }
}
