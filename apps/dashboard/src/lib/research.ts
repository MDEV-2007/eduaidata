import { tr } from "@/lib/i18n";
export interface Project {
  id: string;
  organization_id: string;
  is_synthetic: boolean;
  title: string;
  research_question: string;
  created_by: string | null;
  created_at: string;
}

export interface Analysis {
  id: string;
  project_id: string;
  title: string;
  spec: Record<string, unknown> & { type: string };
  dataset_version_id: string | null;
  model_version_id: string | null;
  result: Record<string, unknown>;
  result_sha256: string;
  code_version: string;
  reruns: number;
  last_rerun_at: string | null;
  reproduced: boolean | null;
  created_at: string;
}

export interface ExportRequest {
  id: string;
  project_id: string;
  organization_id: string;
  dataset_version_id: string;
  gold_table: string;
  file_format: "csv" | "parquet";
  justification: string;
  status: "pending" | "approved" | "rejected";
  requested_by: string | null;
  reviewed_by: string | null;
  review_note: string | null;
  downloads: number;
  created_at: string;
  reviewed_at: string | null;
  expires_at: string | null;
}

export interface ProjectDetail {
  project: Project;
  analyses: Analysis[];
  exports: ExportRequest[];
}

export const ANALYSIS_TYPES = {
  group_comparison: tr("Compare mean scores of two groups (Welch t-test)"),
  anova: tr("Compare mean scores across all groups (one-way ANOVA)"),
  proportion_comparison: tr("Compare correct-answer rates of two groups (z-test)"),
  trend_test: tr("Monthly trend of mean score (weighted regression)"),
  distribution: tr("Score distribution"),
  model_evaluation: tr("Snapshot of a model version's evaluation"),
} as const;

export type AnalysisType = keyof typeof ANALYSIS_TYPES;

export const SCORE_DIMENSIONS = ["grade_level", "assessment_type", "subject_id", "period"] as const;
export const RESPONSE_DIMENSIONS = ["grade_level", "assessment_type", "subject_id", "topic_id", "period"] as const;

export function formatStat(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") {
    if (value !== 0 && Math.abs(value) < 0.001) return value.toExponential(2);
    return Number.isInteger(value) ? value.toLocaleString() : value.toFixed(4).replace(/0+$/, "").replace(/\.$/, "");
  }
  if (Array.isArray(value)) return value.length > 12 ? `${value.length} items` : value.map((v) => formatStat(v)).join(", ");
  if (typeof value === "object") return JSON.stringify(value).slice(0, 120);
  return String(value);
}
