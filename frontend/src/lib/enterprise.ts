/**
 * Phase 7 (enterprise) API types and TanStack Query hooks: API keys, share links, retention,
 * usage, OIDC providers and calendar connections.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { API_BASE, http, parseError } from "@/lib/api";
import type { IntelligencePayload, Peaks, TokenResponse } from "@/lib/types";

// --- Types ------------------------------------------------------------------------------------

export type ApiKeyScope = "read" | "write";

export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  scope: ApiKeyScope;
  last_used_at: string | null;
  last_used_ip: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  created_at: string;
  active: boolean;
}

export interface ApiKeyCreated extends ApiKey {
  key: string;
}

export interface ShareLink {
  id: string;
  meeting_id: string;
  expires_at: string;
  include_transcript: boolean;
  include_notes: boolean;
  include_audio: boolean;
  revoked_at: string | null;
  view_count: number;
  last_viewed_at: string | null;
  created_at: string;
  created_by_name: string | null;
  active: boolean;
}

export interface ShareLinkCreated extends ShareLink {
  url: string;
  token: string;
}

export interface SharedMeeting {
  title: string;
  starts_at: string;
  duration_s: number | null;
  platform: string;
  org_name: string;
  expires_at: string;
  include_transcript: boolean;
  include_notes: boolean;
  include_audio: boolean;
  notes: Partial<IntelligencePayload> | null;
  action_items: { text: string; owner: string | null; due: string | null; status: string; start_s: number | null }[];
  segments: { start_s: number; end_s: number; text: string; speaker: string | null }[];
  speakers: { key: string; name: string; color_index: number }[];
  audio: { url: string; mime: string | null; expires_in: number } | null;
  peaks: Peaks | null;
}

export interface Retention {
  retention_days: number | null;
  meetings_affected_now: number;
  last_run_at: string | null;
}

export interface RetentionRun {
  meetings_deleted: number;
  objects_deleted: number;
  share_links_purged: number;
  api_keys_purged: number;
  speaker_profiles_purged: number | null;
  errors: string[];
}

export interface Usage {
  from: string;
  to: string;
  months: { month: string; team_id: string | null; team_name: string; audio_hours: number; meetings: number }[];
  meetings_created: number;
  jobs_total: number;
  jobs_by_status: Record<string, number>;
  failure_rate: number;
  stage_timings: { stage: string; runs: number; avg_s: number; max_s: number }[];
  llm_tokens_in: number;
  llm_tokens_out: number;
  llm_runs: number;
  storage_bytes: number;
  queue_depth: number;
  running: number;
}

export interface AuthProviderInfo {
  id: "google" | "microsoft" | string;
  name: string;
  start_url: string;
}

export interface CalendarConnection {
  id: string;
  kind: string;
  name: string;
  url_host: string;
  auto_join: boolean;
  default_team_id: string | null;
  last_synced_at: string | null;
  error: string | null;
  created_at: string;
  upcoming_count: number;
}

export type CalendarEventStatus = "upcoming" | "scheduled" | "no_link" | "cancelled" | "failed";

export interface CalendarEvent {
  id: string;
  connection_id: string;
  title: string;
  starts_at: string;
  ends_at: string;
  meeting_url: string | null;
  platform: string | null;
  bot_session_id: string | null;
  meeting_id: string | null;
  status: CalendarEventStatus;
  error: string | null;
}

export interface CalendarSync {
  connection: CalendarConnection;
  events_found: number;
  with_meeting_link: number;
}

// --- Keys -------------------------------------------------------------------------------------

export const enterpriseKeys = {
  apiKeys: ["api-keys"] as const,
  shares: (meetingId: string) => ["meetings", meetingId, "shares"] as const,
  sharedMeeting: (token: string) => ["share", token] as const,
  retention: ["admin", "retention"] as const,
  usage: (from: string, to: string) => ["admin", "usage", from, to] as const,
  providers: ["auth", "providers"] as const,
  calendars: ["calendar", "connections"] as const,
  calendarEvents: ["calendar", "events"] as const,
};

// --- API keys ---------------------------------------------------------------------------------

export function useApiKeys() {
  return useQuery({ queryKey: enterpriseKeys.apiKeys, queryFn: () => http.get<ApiKey[]>("/api-keys") });
}

export function useCreateApiKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; scope: ApiKeyScope; expires_in_days: number | null }) =>
      http.post<ApiKeyCreated>("/api-keys", body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: enterpriseKeys.apiKeys }),
  });
}

export function useRevokeApiKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => http.delete(`/api-keys/${id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: enterpriseKeys.apiKeys }),
  });
}

// --- Share links ------------------------------------------------------------------------------

export function useShareLinks(meetingId: string, enabled = true) {
  return useQuery({
    queryKey: enterpriseKeys.shares(meetingId),
    queryFn: () => http.get<ShareLink[]>(`/meetings/${meetingId}/shares`),
    enabled,
  });
}

export function useCreateShareLink(meetingId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: {
      expires_in_days: number;
      include_transcript: boolean;
      include_notes: boolean;
      include_audio: boolean;
    }) => http.post<ShareLinkCreated>(`/meetings/${meetingId}/shares`, body),
    onSuccess: () => void qc.invalidateQueries({ queryKey: enterpriseKeys.shares(meetingId) }),
  });
}

export function useRevokeShareLink(meetingId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (shareId: string) => http.delete(`/meetings/${meetingId}/shares/${shareId}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: enterpriseKeys.shares(meetingId) }),
  });
}

/** Public: no Authorization header, no refresh attempt (the viewer is not signed in). */
export function useSharedMeeting(token: string) {
  return useQuery({
    queryKey: enterpriseKeys.sharedMeeting(token),
    queryFn: async () => {
      const res = await fetch(`${API_BASE}/share/${encodeURIComponent(token)}`, { credentials: "omit" });
      if (!res.ok) throw await parseError(res);
      return (await res.json()) as SharedMeeting;
    },
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: Infinity,
  });
}

// --- Retention and usage (org admins) ---------------------------------------------------------

export function useRetention() {
  return useQuery({ queryKey: enterpriseKeys.retention, queryFn: () => http.get<Retention>("/admin/retention") });
}

export function useUpdateRetention() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (retention_days: number | null) => http.put<Retention>("/admin/retention", { retention_days }),
    onSuccess: (data) => qc.setQueryData(enterpriseKeys.retention, data),
  });
}

export function useRunRetention() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => http.post<RetentionRun>("/admin/retention/run"),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: enterpriseKeys.retention });
      void qc.invalidateQueries({ queryKey: ["meetings"] });
    },
  });
}

export function useUsage(from: string, to: string) {
  const qs = new URLSearchParams({ from, to });
  return useQuery({
    queryKey: enterpriseKeys.usage(from, to),
    queryFn: () => http.get<Usage>(`/admin/usage?${qs.toString()}`),
    placeholderData: (prev) => prev,
  });
}

// --- OIDC -------------------------------------------------------------------------------------

export function useAuthProviders() {
  return useQuery({
    queryKey: enterpriseKeys.providers,
    queryFn: () => http.get<AuthProviderInfo[]>("/auth/providers", { noRetry: true }),
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function exchangeOidcCode(code: string) {
  return http.post<TokenResponse>("/auth/oidc/exchange", { code }, { noRetry: true });
}

export const OIDC_ERRORS: Record<string, string> = {
  cancelled: "Sign-in was cancelled.",
  not_invited: "No MeetMind account uses this email address. Ask an organization admin for an invite.",
  email_unverified: "Your email address is not verified by the sign-in provider.",
  email_missing: "The sign-in provider did not share your email address.",
  domain_not_allowed: "Your email domain is not allowed to sign in here.",
  account_disabled: "This account is disabled.",
  account_not_allowed: "Personal Microsoft accounts cannot sign in; use your work account.",
  provider_unavailable: "This sign-in provider is not configured.",
  provider_unreachable: "The sign-in provider could not be reached. Try again in a moment.",
  state_missing: "The sign-in session expired. Please try again.",
  state_invalid: "The sign-in request did not match. Please try again.",
  token_invalid: "The sign-in provider's answer could not be verified.",
  token_exchange_failed: "The sign-in provider rejected the request. Please try again.",
  code_missing: "The sign-in provider returned no authorization code.",
  server_error: "Sign-in failed because of a server problem. Please try again.",
};

// --- Calendar ---------------------------------------------------------------------------------

export function useCalendars() {
  return useQuery({
    queryKey: enterpriseKeys.calendars,
    queryFn: () => http.get<CalendarConnection[]>("/calendar/connections"),
  });
}

export function useCalendarEvents() {
  return useQuery({
    queryKey: enterpriseKeys.calendarEvents,
    queryFn: () => http.get<CalendarEvent[]>("/calendar/events"),
    refetchInterval: 60_000,
  });
}

function useInvalidateCalendar() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: enterpriseKeys.calendars });
    void qc.invalidateQueries({ queryKey: enterpriseKeys.calendarEvents });
  };
}

export function useAddCalendar() {
  const invalidate = useInvalidateCalendar();
  return useMutation({
    mutationFn: (body: { name: string; ics_url: string; auto_join: boolean; default_team_id: string | null }) =>
      http.post<CalendarSync>("/calendar/connections", body),
    onSuccess: invalidate,
  });
}

export function useUpdateCalendar() {
  const invalidate = useInvalidateCalendar();
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string; name?: string; auto_join?: boolean; default_team_id?: string | null }) =>
      http.patch<CalendarConnection>(`/calendar/connections/${id}`, body),
    onSuccess: invalidate,
  });
}

export function useRemoveCalendar() {
  const invalidate = useInvalidateCalendar();
  return useMutation({
    mutationFn: (id: string) => http.delete(`/calendar/connections/${id}`),
    onSuccess: invalidate,
  });
}

export function useSyncCalendar() {
  const invalidate = useInvalidateCalendar();
  return useMutation({
    mutationFn: (id: string) => http.post<CalendarSync>(`/calendar/connections/${id}/sync`),
    onSettled: invalidate,
  });
}

export function useSendNotetaker() {
  const invalidate = useInvalidateCalendar();
  return useMutation({
    mutationFn: (eventId: string) => http.post<CalendarEvent>(`/calendar/events/${eventId}/notetaker`),
    onSettled: invalidate,
  });
}

// --- Formatting -------------------------------------------------------------------------------

export function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 10 ? 0 : 1)} ${units[unit]}`;
}

export function formatCount(n: number) {
  return new Intl.NumberFormat(undefined, { notation: n >= 100_000 ? "compact" : "standard" }).format(n);
}
