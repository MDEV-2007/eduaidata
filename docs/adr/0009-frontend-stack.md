# ADR-0009: Next.js + shadcn/ui + ECharts frontend

Status: Proposed

## Decision
Next.js (App Router), TypeScript strict, Tailwind, shadcn/ui, TanStack Query for server
state, Zustand only for cross-page UI state. Charts: ECharts (handles large series and
heatmaps needed for question/trend analytics better than Recharts). Tokens in httpOnly
cookies; the dashboard calls the API through a same-origin proxy. Palette: deep navy,
white, slate gray, emerald accent.

## Consequences
+ Enterprise-grade components without a heavy design system.
- ECharts bundle is large; load per route.
