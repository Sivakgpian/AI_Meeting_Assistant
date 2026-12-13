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

export type MeetingStatus = "scheduled" | "capturing" | "uploaded" | "processing" | "ready" | "failed";
export type Platform = "meet" | "teams" | "zoom" | "in_person" | "upload" | "other";
export type Visibility = "private" | "team";
export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";
export type StageStatus = "pending" | "running" | "done" | "failed" | "skipped";

export interface JobStage {
  stage: string;
  status: StageStatus;
  started_at: string | null;
  finished_at: string | null;
  metrics: Record<string, unknown>;
  error: string | null;
}

export interface Job {
  id: string;
  meeting_id: string;
  kind: string;
  start_stage: string;
  status: JobStatus;
  attempt: number;
  max_attempts: number;
  progress: number;
  current_stage: string | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  stages: JobStage[];
}

export interface Meeting {
  id: string;
  title: string;
  team_id: string | null;
  team_name: string | null;
  owner_user_id: string | null;
  owner_name: string | null;
  starts_at: string;
  ends_at: string | null;
  duration_s: number | null;
  platform: Platform;
  source: string;
  visibility: Visibility;
  status: MeetingStatus;
  language: string;
  error: string | null;
  created_at: string;
  updated_at: string;
  latest_job: Job | null;
}

export interface Recording {
  id: string;
  kind: "original" | "channel" | "normalized" | "peaks";
  original_filename: string | null;
  mime: string | null;
  size_bytes: number | null;
  duration_s: number | null;
  sample_rate: number | null;
  channels: number | null;
  channel_index: number | null;
  channel_map: Record<string, unknown>;
  created_at: string;
}

export interface MeetingDetail extends Meeting {
  recordings: Recording[];
  current_version_id: string | null;
  consent_notice: string | null;
}

export interface MeetingList {
  items: Meeting[];
  next_cursor: string | null;
  total: number;
}

export interface AudioUrl {
  url: string;
  expires_in: number;
  mime: string | null;
  kind: string;
}

export interface Peaks {
  version: number;
  sample_rate: number;
  duration_s: number;
  samples_per_point: number;
  length: number;
  min: number[];
  max: number[];
}

export interface TranscriptWord {
  i: number;
  s: number;
  e: number;
  t: string;
  c: number | null;
  ch: number | null;
}

export interface TranscriptSegment {
  id: string;
  idx: number;
  start_s: number;
  end_s: number;
  text: string;
  speaker_key: string | null;
  speaker_id: string | null;
  /** Raw cluster label, only set when the key has no speaker row (aligned under an older run). */
  speaker_label?: string | null;
  channel: number | null;
  has_overlap: boolean;
  confidence: number | null;
  words: TranscriptWord[];
}

export type SpeakerSource = "diarization" | "channel" | "platform" | "voiceprint" | "manual";

export interface Speaker {
  id: string;
  key: string;
  display_name: string;
  user_id: string | null;
  user_name: string | null;
  source: SpeakerSource;
  confidence: number | null;
  color_index: number;
  order_index: number;
  merged_into_id: string | null;
  talk_time_s: number;
  word_count: number;
  segment_count: number;
  share: number;
}

export interface TranscriptVersion {
  id: string;
  kind: "asr_raw" | "glossary_corrected" | "llm_corrected" | "user_edited";
  parent_id: string | null;
  is_current: boolean;
  asr_backend: string | null;
  asr_model: string | null;
  config: Record<string, unknown>;
  stats: Record<string, unknown>;
  created_by_user_id: string | null;
  note: string | null;
  created_at: string;
}

export interface Transcript {
  version: TranscriptVersion;
  segments: TranscriptSegment[];
  speakers: Speaker[];
}

export interface ProgressEvent {
  type: "progress" | "status" | "snapshot" | "pong";
  job_id: string;
  meeting_id: string;
  status: JobStatus;
  stage: string | null;
  stage_pct: number;
  overall_pct: number;
  message: string | null;
  extra?: { stages?: { stage: string; status: StageStatus }[] } | null;
}

export interface WorkerSystem {
  gpu: Record<string, unknown>;
  device: string;
  device_reason: string;
  asr_backend: string;
  asr_model: string;
  queue_depth: number;
  running: number;
}

export interface Health {
  status: string;
  version: string;
  env: string;
  database?: string;
  redis?: string;
}
