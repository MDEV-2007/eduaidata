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
