/** Meeting capture (Phase 5): bot sessions through Attendee. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { http } from "@/lib/api";
import { meetingKeys } from "@/lib/queries";
import type { MeetingStatus, Platform, Visibility } from "@/lib/types";

export type BotStatus =
  | "scheduled"
  | "joining"
  | "in_meeting"
  | "recording"
  | "leaving"
  | "processing"
  | "ended"
  | "completed"
  | "failed"
  | "cancelled";

export interface CaptureStatus {
  provider: string;
  configured: boolean;
  reason: string | null;
  webhook_configured: boolean;
  webhook_reason: string | null;
  webhook_url: string | null;
  bot_display_name: string;
  sync_interval_s: number;
}

export interface BotParticipant {
  id: string;
  display_name: string;
  platform_participant_id: string;
  is_host: boolean;
  joined_at: string | null;
  left_at: string | null;
  speech_events: number;
}

export interface BotSession {
  id: string;
  meeting_id: string;
  provider: string;
  external_id: string | null;
  meeting_url: string;
  normalized_url: string;
  platform: Platform;
  status: BotStatus;
  provider_state: string | null;
  is_active: boolean;
  join_at: string | null;
  bot_name: string;
  error: string | null;
  recording_fetched_at: string | null;
  ended_at: string | null;
  created_by_user_id: string | null;
  created_at: string;
  updated_at: string;
  meeting: {
    id: string;
    title: string;
    status: MeetingStatus;
    platform: Platform;
    team_id: string | null;
    starts_at: string;
    error: string | null;
  } | null;
  participants: BotParticipant[];
}

export interface CreateBotInput {
  meeting_url: string;
  title?: string;
  team_id?: string;
  visibility?: Visibility;
  join_at?: string;
}

export const ACTIVE_BOT_STATUSES: BotStatus[] = ["scheduled", "joining", "in_meeting", "recording", "leaving", "processing", "ended"];
export const LIVE_BOT_STATUSES: BotStatus[] = ["joining", "in_meeting", "recording", "leaving", "processing", "ended"];

export const captureKeys = {
  status: ["capture", "status"] as const,
  bots: ["capture", "bots"] as const,
  bot: (id: string) => ["capture", "bots", id] as const,
};

export function useCaptureStatus() {
  return useQuery({ queryKey: captureKeys.status, queryFn: () => http.get<CaptureStatus>("/capture/status") });
}

export function useBots() {
  return useQuery({
    queryKey: captureKeys.bots,
    queryFn: () => http.get<{ items: BotSession[] }>("/capture/bots?limit=50"),
    // Live status: poll every 5 s while any bot is still active.
    refetchInterval: (query) => (query.state.data?.items.some((b) => b.is_active) ? 5000 : false),
  });
}

export function useCreateBot() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: CreateBotInput) => http.post<BotSession>("/capture/bots", input),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: captureKeys.bots });
      void qc.invalidateQueries({ queryKey: meetingKeys.all });
    },
  });
}

export function useLeaveBot() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => http.post<BotSession>(`/capture/bots/${id}/leave`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: captureKeys.bots });
      void qc.invalidateQueries({ queryKey: meetingKeys.all });
    },
  });
}

/**
 * Cheap pre-check before calling the API: does the text mention a supported meeting host?
 * Deliberately loose (Teams v2 fragment links, Outlook Safe Links and Google redirect wrappers
 * carry the real link encoded); meetmind.capture.urls on the server is authoritative and
 * returns the precise reason when a link is not a join link.
 */
export function looksLikeMeetingLink(text: string): boolean {
  return /(meet\.google\.com|teams\.microsoft\.com|teams\.live\.com|zoom\.us|zoomgov\.com|safelinks\.protection\.outlook\.com|google\.com\/url)/i.test(
    text,
  );
}
