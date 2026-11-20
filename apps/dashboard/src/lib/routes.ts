"use client";

import { useParams, useSearchParams } from "next/navigation";

/** True in the Electron desktop build (static export, no dynamic segments). */
export const IS_DESKTOP = process.env.NEXT_PUBLIC_EI_DESKTOP === "1";

/**
 * Link to a detail page. The web build uses `/ml/<id>`; the desktop static export cannot
 * prerender unknown ids, so it uses `/ml/view/?id=<id>` (same page component).
 */
export function detailHref(base: string, id: string, query = ""): string {
  const extra = query ? `&${query}` : "";
  return IS_DESKTOP
    ? `${base}/view/?id=${encodeURIComponent(id)}${extra}`
    : `${base}/${encodeURIComponent(id)}${query ? `?${query}` : ""}`;
}

/** The detail id from either the `[id]` segment (web) or `?id=` (desktop). */
export function useRouteId(): string {
  const params = useParams<{ id?: string }>();
  const search = useSearchParams();
  return params?.id ?? search.get("id") ?? "";
}
