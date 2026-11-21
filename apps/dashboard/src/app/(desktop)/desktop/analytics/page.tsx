"use client";

import { ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { PageHeader, Panel } from "@/components/desktop/kit";
import { can, useMe } from "@/lib/session";
import { tr } from "@/lib/i18n";

/**
 * Entry points to the analytics already implemented in this repository. No figure is
 * computed here: each link opens the validated page that owns the calculation.
 */
const CAPABILITIES = [
  {
    title: tr("Assessment analytics"),
    href: "/analytics/assessments/",
    text: tr("Average score, difficulty index and completion rate per test version, from gold cells with the minimum cell size applied."),
    code: "modules/analytics",
  },
  {
    title: tr("Question-level analytics"),
    href: "/analytics/questions/",
    text: tr("Per-question correct rate, item–total discrimination, approximate response time and Rasch difficulty from the deployed calibration."),
    code: "modules/analytics",
  },
  {
    title: tr("Psychometrics · Rasch calibration"),
    href: "/desktop/ml/",
    text: tr("Rasch 1PL item difficulty with standard errors and infit/outfit statistics, trained and reviewed as model versions."),
    code: "modules/ml/irt.py",
  },
  {
    title: tr("Subjects and topics"),
    href: "/analytics/subjects/",
    text: tr("Average score by subject, correct rate by topic (weakest first) and the most common mistakes per topic."),
    code: "modules/analytics",
  },
  {
    title: tr("Research pipelines"),
    href: "/research/",
    text: tr("Research projects with Welch t-test, one-way ANOVA, two-proportion z-test and weighted trend, plus approved exports."),
    code: "modules/research/stats.py",
  },
  {
    title: tr("Analytics Assistant"),
    href: "/analytics/assistant/",
    text: tr("Deterministic question answering over the semantic metric registry; no language-model provider."),
    code: "modules/assistant",
  },
  {
    title: tr("Data quality"),
    href: "/desktop/data/",
    text: tr("Source quality status, import reject rates and dataset quality scores."),
    code: "modules/ingestion/validation.py",
  },
];

export default function AnalyticsHubPage() {
  const me = useMe();
  const allowed = can(me.data, "gold:read");
  return (
    <>
      <PageHeader
        title={tr("Analytics")}
        subtitle={tr("Research-grade analytics built into the platform. Student-facing IlmIldizi dashboards are intentionally not duplicated here.")}
      />
      {!allowed ? (
        <p className="text-sm text-zinc-500">{tr("Your role does not include analytics access (gold:read).")}</p>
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
