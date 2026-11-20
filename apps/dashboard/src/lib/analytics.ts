"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo } from "react";
import { api } from "@/lib/api";

/** Response envelope of every /analytics endpoint (apps/api/.../analytics/service.py). */
export interface Envelope<T> {
  organization_id: string;
  synthetic: boolean;
  dataset_version: number | null;
  dataset_version_id?: string;
  published_at?: string | null;
  k_threshold?: number;
  suppression?: { cells: number; suppressed: number } | null;
  ignored_filters?: string[];
  message?: string;
  data: T | null;
}

export interface ScoreBlock {
  attempts: number;
  average_score: number | null;
  stddev: number | null;
  ci95: [number, number] | null;
  completion_rate: number | null;
  median_score_approx?: number | null;
  score_distribution?: number[];
}

export interface ActivityCell {
  suppressed: boolean;
  learners: number | null;
  attempts: number | null;
}

/** /analytics/activity: not an Envelope<T>; ``available`` false = unavailable, not zero. */
export interface Activity {
  dataset_version: number | null;
  available?: boolean;
  message?: string;
  scope?: string;
  total?: ActivityCell | null;
  months?: (ActivityCell & { period: string })[];
  suppressed_months?: number;
}

export interface SourceStatus {
  name: string;
  is_active: boolean;
  quality: string | null;
  last_successful_sync_at: string | null;
  last_failed_sync_at: string | null;
  last_checkpoint_at: string | null;
  import_jobs: number;
  failed_jobs: number;
  accepted_rows: number;
  rejected_rows: number;
  last_import_at: string | null;
}

export interface DataStatusInfo {
  organization_id: string;
  synthetic: boolean;
  sources: SourceStatus[];
  accepted_rows: number;
  rejected_rows: number;
  published_version: number | null;
  published_at: string | null;
  gold_built_at: string | null;
  gold_cells: Record<string, { cells: number; suppressed: number }>;
}

export interface Overview extends ScoreBlock {
  assessments: number;
  subjects_covered: number;
  topics_analyzed: number;
  first_period: string | null;
  last_period: string | null;
  gold_built_at: string | null;
  processed_records: number;
  data_quality_score: number | null;
  last_import_at: string | null;
  newer_version_pending_review: boolean;
}

export interface TrendPoint extends ScoreBlock {
  period: string;
}

export interface Trends {
  granularity: string;
  sufficient_history: boolean;
  min_periods: number;
  points: TrendPoint[];
  last_change: number | null;
}

export interface SubjectRow extends ScoreBlock {
  subject_id: string;
  subject: string;
  periods: number;
  improvement_last_period: number | null;
}

export interface TopicRow {
  topic_id: string | null;
  topic: string;
  subject_id: string;
  subject: string;
  responses: number;
  correct_rate: number | null;
  incorrect_rate: number | null;
  completion_rate: number | null;
  strength: "strong" | "weak" | "typical";
  progress: { period: string; correct_rate: number | null }[];
  common_mistakes: { question_id: string; question: string; incorrect_rate: number | null }[];
}

export interface QuestionRow {
  question_id: string;
  question: string;
  subject: string;
  topic: string;
  responses: number;
  correct_rate: number | null;
  unanswered_rate: number | null;
  response_time_ms_approx: number | null;
  discrimination_index: number | null;
  irt_difficulty: number | null;
  irt_standard_error: number | null;
  calibration_status: "calibrated" | "misfit" | "uncalibrated";
  flags: string[];
}

export interface AssessmentRow extends ScoreBlock {
  assessment_id: string;
  assessment: string;
  subject: string;
  assessment_type: string;
  difficulty_index: number | null;
  average_duration_s: number | null;
  first_period: string;
  last_period: string;
}

export interface SubjectDetail {
  subject_id: string;
  subject: string;
  by_period: TrendPoint[];
  by_grade: (ScoreBlock & { grade_level: number })[];
  by_assessment_type: (ScoreBlock & { assessment_type: string })[];
  topics: TopicRow[];
  hardest_questions: QuestionRow[];
}

export interface FilterOptions {
  subjects: { id: string; label: string }[];
  grades: number[];
  assessment_types: string[];
  topics: { id: string; subject_id: string; label: string }[];
  first_period: string | null;
  last_period: string | null;
}

export const FILTER_KEYS = [
  "organization_id",
  "synthetic",
  "date_from",
  "date_to",
  "subject_id",
  "grade",
  "assessment_type",
  "topic_id",
] as const;
export type FilterKey = (typeof FILTER_KEYS)[number];
export type FilterState = Partial<Record<FilterKey, string>>;

/** Filters live in the URL so every view is shareable and all panels agree. */
export function useAnalyticsFilters() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const filters = useMemo(() => {
    const state: FilterState = {};
    for (const key of FILTER_KEYS) {
      const value = params.get(key);
      if (value) state[key] = value;
    }
    return state;
  }, [params]);

  const setFilters = useCallback(
    (patch: FilterState) => {
      const next = new URLSearchParams(params.toString());
      for (const [key, value] of Object.entries(patch)) {
        if (value) next.set(key, value);
        else next.delete(key);
      }
      router.replace(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [params, pathname, router],
  );
  return { filters, setFilters, query: params.toString() };
}

export function useAnalytics<T>(path: string, filters: FilterState, extra: Record<string, string> = {}) {
  const query = { ...filters, ...extra };
  return useQuery({
    queryKey: ["analytics", path, query],
    queryFn: () => api<Envelope<T>>(`/analytics${path}`, { query }),
    enabled: !!filters.organization_id,
    placeholderData: keepPreviousData,
  });
}

export function exportHref(view: string, filters: FilterState): string {
  const params = new URLSearchParams({ view });
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  return `/api/v1/analytics/export.csv?${params.toString()}`;
}

export const pct = (value: number | null | undefined, digits = 1): string =>
  value === null || value === undefined ? "—" : `${(value * 100).toFixed(digits)}%`;

export const num = (value: number | null | undefined, digits = 1): string =>
  value === null || value === undefined ? "—" : value.toLocaleString("en-US", { maximumFractionDigits: digits });

export const monthLabel = (iso: string): string =>
  new Intl.DateTimeFormat("en-GB", { month: "short", year: "numeric" }).format(new Date(iso));
