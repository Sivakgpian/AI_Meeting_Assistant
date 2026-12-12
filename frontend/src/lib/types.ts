export type TeamRole = "team_admin" | "member";

export interface TeamMembership {
  team_id: string;
  team_name: string;
  role: TeamRole;
}

export interface User {
  id: string;
  email: string;
  name: string;
  is_org_admin: boolean;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  teams: TeamMembership[];
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  settings: Record<string, unknown>;
}

export interface SetupStatus {
  needs_setup: boolean;
  allow_registration: boolean;
  version: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface MeResponse {
  user: User;
  organization: Organization;
}

export interface Team {
  id: string;
  name: string;
  slug: string;
  description: string | null;
  created_at: string;
  member_count: number;
  my_role: TeamRole | null;
}

export interface TeamMember {
  user_id: string;
  email: string;
  name: string;
  role: TeamRole;
  joined_at: string;
}

export interface Invite {
  id: string;
  email: string;
  is_org_admin: boolean;
  team_id: string | null;
  team_role: string | null;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  created_at: string;
  link?: string | null;
}

export interface InvitePreview {
  email: string;
  org_name: string;
  team_name: string | null;
  expires_at: string;
}

export interface AuditEntry {
  id: string;
  action: string;
  actor_user_id: string | null;
  target_type: string | null;
  target_id: string | null;
  ip: string | null;
  meta: Record<string, unknown>;
  created_at: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Health {
  status: string;
  version: string;
  env: string;
  database?: string;
  redis?: string;
}
