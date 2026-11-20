// Mirrors the API response schemas (apps/api/src/eduintel/modules/*/schemas|router).

export type Role =
  | "super_admin"
  | "platform_admin"
  | "data_engineer"
  | "data_analyst"
  | "ml_engineer"
  | "researcher"
  | "organization_admin"
  | "api_consumer";

export const ROLES: readonly Role[] = [
  "super_admin",
  "platform_admin",
  "data_engineer",
  "data_analyst",
  "ml_engineer",
  "researcher",
  "organization_admin",
  "api_consumer",
];

export interface RoleGrant {
  id: string;
  role: Role;
  organization_id: string | null;
}

export interface User {
  id: string;
  email: string;
  display_name: string;
  is_active: boolean;
  mfa_enabled: boolean;
  last_login_at: string | null;
  created_at: string;
  role_assignments: RoleGrant[];
}

export interface Me {
  user: User;
  permissions: string[];
  mfa_verified: boolean;
  mfa_enrollment_required: boolean;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  is_active: boolean;
  created_at: string;
}

export interface AuditEntry {
  id: number;
  occurred_at: string;
  actor_type: string;
  actor_id: string | null;
  organization_id: string | null;
  action: string;
  resource_type: string | null;
  resource_id: string | null;
  outcome: string;
  request_id: string | null;
  metadata: Record<string, unknown>;
}

export interface AuditPage {
  items: AuditEntry[];
  next_before_id: number | null;
}

export interface DataSource {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  source_type: "platform" | "institution" | "public_dataset" | "synthetic";
  integration_method: string;
  is_synthetic: boolean;
  is_active: boolean;
  retention_policy: string;
  data_quality_status: "unknown" | "healthy" | "degraded" | "failing";
  last_successful_sync_at: string | null;
  last_failed_sync_at: string | null;
  created_at: string;
}

export interface DataContract {
  id: string;
  source_id: string;
  dataset: string;
  version: string;
  status: "draft" | "active" | "deprecated" | "retired";
  spec: Record<string, unknown>;
  spec_sha256: string;
  created_by: string | null;
  approved_by: string | null;
  approved_at: string | null;
  created_at: string;
}

export type JobStatus =
  | "pending"
  | "processing"
  | "completed"
  | "partially_completed"
  | "failed"
  | "cancelled";

export interface ImportJob {
  id: string;
  organization_id: string;
  source_id: string;
  contract_id: string;
  dataset: string;
  status: JobStatus;
  is_synthetic: boolean;
  file_format: string;
  file_sha256: string;
  file_size_bytes: number;
  declared_record_count: number;
  total_rows: number | null;
  accepted_rows: number | null;
  rejected_rows: number | null;
  error_code: string | null;
  error_message: string | null;
  report: Record<string, unknown>;
  attempts: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface DatasetVersion {
  id: string;
  version: number;
  is_current: boolean;
  row_count: number;
  quality_score: string;
  privacy_status: "restricted" | "pending_review" | "approved" | "rejected" | "stale";
  retention_policy: string;
  lineage: Record<string, unknown>;
  created_at: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
}

export interface VersionReview {
  dataset: { name: string; layer: string; is_synthetic: boolean };
  organization: { id: string; name: string | null };
  version: number;
  status: DatasetVersion["privacy_status"];
  created_at: string;
  row_count: number;
  quality_score: number;
  contract_version: string | null;
  imports: {
    import_job_id: string;
    source: string | null;
    dataset: string;
    status: string;
    total_rows: number | null;
    accepted_rows: number | null;
    rejected_rows: number | null;
    finished_at: string | null;
  }[];
  accepted_rows: number;
  rejected_rows: number;
  suppressed_cells: Record<string, number>;
  review: {
    two_person_required: boolean;
    responsible_user_ids: string[];
    you_can_review: boolean;
    reason: string | null;
    reviewed_by: string | null;
    reviewed_at: string | null;
  };
}

export interface DatasetSummary {
  id: string;
  organization_id: string;
  name: string;
  layer: "silver" | "gold";
  is_synthetic: boolean;
  schema_version: string;
  current_version: DatasetVersion | null;
}
