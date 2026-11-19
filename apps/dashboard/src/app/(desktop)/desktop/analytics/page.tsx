"use client";

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { PageHeader, Panel } from "@/components/desktop/kit";
import { can, useMe } from "@/lib/session";

/**
 * Entry points to the analytics already implemented in this repository. No figure is
 * computed here: each link opens the validated page that owns the calculation.
 */
const CAPABILITIES = [
  {
    title: "Assessment analytics",
    href: "/analytics/assessments/",
    text: "Average score, difficulty index and completion rate per test version, from gold cells with the minimum cell size applied.",
    code: "modules/analytics",
  },
  {
    title: "Question-level analytics",
    href: "/analytics/questions/",
    text: "Per-question correct rate, item–total discrimination, approximate response time and Rasch difficulty from the deployed calibration.",
    code: "modules/analytics",
  },
  {
    title: "Psychometrics · Rasch calibration",
    href: "/desktop/ml/",
    text: "Rasch 1PL item difficulty with standard errors and infit/outfit statistics, trained and reviewed as model versions.",
    code: "modules/ml/irt.py",
  },
  {
    title: "Subjects and topics",
    href: "/analytics/subjects/",
    text: "Average score by subject, correct rate by topic (weakest first) and the most common mistakes per topic.",
    code: "modules/analytics",
  },
  {
    title: "Research pipelines",
    href: "/research/",
    text: "Research projects with Welch t-test, one-way ANOVA, two-proportion z-test and weighted trend, plus approved exports.",
    code: "modules/research/stats.py",
  },
  {
    title: "Analytics Assistant",
    href: "/analytics/assistant/",
    text: "Deterministic question answering over the semantic metric registry; no language-model provider.",
    code: "modules/assistant",
  },
  {
    title: "Data quality",
    href: "/desktop/data/",
    text: "Source quality status, import reject rates and dataset quality scores.",
    code: "modules/ingestion/validation.py",
  },
];

export default function AnalyticsHubPage() {
  const me = useMe();
  const allowed = can(me.data, "gold:read");
  return (
    <>
      <PageHeader
        title="Analytics"
        subtitle="Research-grade analytics built into the platform. Student-facing IlmIldizi dashboards are intentionally not duplicated here."
      />
      {!allowed ? (
        <p className="text-sm text-zinc-500">Your role does not include analytics access (gold:read).</p>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {CAPABILITIES.map((c) => (
            <Link key={c.title} href={c.href} className="group">
              <Panel className="h-full transition-colors group-hover:border-emerald-400/30">
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-sm font-medium text-zinc-100">{c.title}</h3>
                  <ArrowUpRight className="size-4 text-zinc-600 group-hover:text-emerald-400" />
                </div>
                <p className="mt-2 text-sm text-zinc-400">{c.text}</p>
                <p className="mt-3 font-mono text-[11px] text-zinc-600">{c.code}</p>
              </Panel>
            </Link>
          ))}
        </div>
      )}
    </>
  );
}
