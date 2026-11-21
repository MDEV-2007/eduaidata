import { tr } from "@/lib/i18n";
export type ModelTask = "performance_prediction" | "question_calibration";

export const MODEL_TASK_LABEL: Record<ModelTask, string> = {
  performance_prediction: tr("Performance prediction"),
  question_calibration: tr("Question calibration (Rasch)"),
};

export interface ModelVersion {
  id: string;
  organization_id: string;
  is_synthetic: boolean;
  task: ModelTask;
  version: number;
  algorithm: string | null;
  training_status: "queued" | "training" | "trained" | "insufficient_data" | "failed";
  approval_status: "not_reviewable" | "pending_review" | "approved" | "rejected";
  deployment_status: "not_deployed" | "deployed" | "retired";
  training_dataset_version_ids: string[];
  parameters: Record<string, unknown>;
  metrics: Record<string, number>;
  evaluation: Record<string, unknown>;
  artifact_sha256: string | null;
  code_version: string;
  error_message: string | null;
  trained_by: string | null;
  reviewed_by: string | null;
  created_at: string;
  finished_at: string | null;
  reviewed_at: string | null;
  deployed_at: string | null;
}

export interface Calibration {
  question_id: string;
  subject_id: string;
  difficulty: number;
  standard_error: number;
  infit: number;
  outfit: number;
  responses: number;
}

export function statusTone(status: string): "neutral" | "success" | "warning" | "danger" {
  if (["trained", "approved", "deployed"].includes(status)) return "success";
  if (["pending_review", "queued", "training"].includes(status)) return "warning";
  if (["failed", "rejected", "insufficient_data"].includes(status)) return "danger";
  return "neutral";
}
