import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, http } from "@/lib/api";
import type {
  ActionItem,
  ActionItemList,
  ActionItemPatch,
  AudioUrl,
  Intelligence,
  AuditEntry,
  Health,
  Invite,
  Job,
  Meeting,
  MeetingDetail,
  MeetingList,
  Page,
  Peaks,
  SetupStatus,
  Speaker,
  Team,
  TeamMember,
  TeamRole,
  Transcript,
  TranscriptVersion,
  User,
  WorkerSystem,
} from "@/lib/types";

export const keys = {
  setup: ["setup"] as const,
  health: ["health"] as const,
  users: ["users"] as const,
  teams: ["teams"] as const,
  team: (id: string) => ["teams", id] as const,
  members: (id: string) => ["teams", id, "members"] as const,
  invites: ["invites"] as const,
  audit: (params: Record<string, string | number | undefined>) => ["audit", params] as const,
};

export function useSetupStatus() {
  return useQuery({ queryKey: keys.setup, queryFn: () => http.get<SetupStatus>("/auth/setup", { noRetry: true }) });
}

export function useHealth() {
  return useQuery({ queryKey: keys.health, queryFn: () => http.get<Health>("/health/ready"), refetchInterval: 30_000 });
}

export function useUsers() {
  return useQuery({ queryKey: keys.users, queryFn: () => http.get<User[]>("/users") });
}

export function useTeams() {
  return useQuery({ queryKey: keys.teams, queryFn: () => http.get<Team[]>("/teams") });
}

export function useTeam(id: string) {
  return useQuery({ queryKey: keys.team(id), queryFn: () => http.get<Team>(`/teams/${id}`) });
}

export function useTeamMembers(id: string) {
  return useQuery({ queryKey: keys.members(id), queryFn: () => http.get<TeamMember[]>(`/teams/${id}/members`) });
}

export function useInvites(enabled = true) {
  return useQuery({ queryKey: keys.invites, queryFn: () => http.get<Invite[]>("/invites"), enabled });
}

export function useAudit(params: { limit: number; offset: number; action?: string }) {
  const qs = new URLSearchParams({ limit: String(params.limit), offset: String(params.offset) });
  if (params.action) qs.set("action", params.action);
  return useQuery({
    queryKey: keys.audit(params),
    queryFn: () => http.get<Page<AuditEntry>>(`/audit?${qs.toString()}`),
    placeholderData: (prev) => prev,
  });
}

export function useCreateTeam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name: string; description?: string }) => http.post<Team>("/teams", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.teams }),
  });
}

export function useUpdateTeam(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { name?: string; description?: string }) => http.patch<Team>(`/teams/${id}`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.teams });
      qc.invalidateQueries({ queryKey: keys.team(id) });
    },
  });
}

export function useDeleteTeam() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => http.delete(`/teams/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.teams }),
  });
}

export function useAddMember(teamId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { user_id: string; role: TeamRole }) => http.post<TeamMember>(`/teams/${teamId}/members`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.members(teamId) });
      qc.invalidateQueries({ queryKey: keys.teams });
      qc.invalidateQueries({ queryKey: keys.users });
    },
  });
}

export function useUpdateMember(teamId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: TeamRole }) =>
      http.patch<TeamMember>(`/teams/${teamId}/members/${userId}`, { role }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.members(teamId) });
      qc.invalidateQueries({ queryKey: keys.users });
    },
  });
}

export function useRemoveMember(teamId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) => http.delete(`/teams/${teamId}/members/${userId}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.members(teamId) });
      qc.invalidateQueries({ queryKey: keys.teams });
      qc.invalidateQueries({ queryKey: keys.users });
    },
  });
}

export function useCreateInvite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; is_org_admin?: boolean; team_id?: string | null; team_role?: TeamRole | null }) =>
      http.post<Invite>("/invites", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.invites }),
  });
}

export function useRevokeInvite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => http.delete(`/invites/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.invites }),
  });
}

export function useUpdateUser() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string; name?: string; is_org_admin?: boolean; is_active?: boolean }) =>
      http.patch<User>(`/users/${id}`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.users }),
  });
}

export function useChangePassword() {
  return useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) => http.post("/auth/password", body),
  });
}

// --- Meetings -------------------------------------------------------------------------------

export interface MeetingFilters {
  team_id?: string;
  status?: string;
  platform?: string;
  q?: string;
  from?: string; // ISO instant, inclusive (Phase 4 archive date filter)
  to?: string; // ISO instant, inclusive
}

export const meetingKeys = {
  all: ["meetings"] as const,
  list: (filters: MeetingFilters) => ["meetings", "list", filters] as const,
  detail: (id: string) => ["meetings", id] as const,
  transcripts: (id: string) => ["meetings", id, "transcript"] as const, // prefix: every cached version
  transcript: (id: string, version?: string | null) => ["meetings", id, "transcript", version ?? "current"] as const,
  versions: (id: string) => ["meetings", id, "versions"] as const,
  speakers: (id: string) => ["meetings", id, "speakers"] as const,
  peaks: (id: string) => ["meetings", id, "peaks"] as const,
  audio: (id: string) => ["meetings", id, "audio"] as const,
  intelligence: (id: string) => ["meetings", id, "intelligence"] as const,
  actionItems: (id: string) => ["meetings", id, "action-items"] as const,
  job: (id: string) => ["jobs", id] as const,
  system: ["jobs", "system"] as const,
};

export interface ActionItemFilters {
  status?: "open" | "done" | "dismissed" | "all";
  mine?: boolean;
  team_id?: string;
  limit?: number;
  offset?: number;
}

export const actionItemKeys = {
  all: ["action-items"] as const, // prefix: every cross-meeting list
  list: (filters: ActionItemFilters) => ["action-items", "list", filters] as const,
};

function toQuery(params: Record<string, string | number | undefined | null>) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  const s = qs.toString();
  return s ? `?${s}` : "";
}

export function useMeetings(filters: MeetingFilters, cursor?: string | null) {
  return useQuery({
    queryKey: [...meetingKeys.list(filters), cursor ?? ""],
    queryFn: () => http.get<MeetingList>(`/meetings${toQuery({ ...filters, cursor, limit: 25 })}`),
    placeholderData: (prev) => prev,
  });
}

export function useRecentMeetings(limit = 6) {
  return useQuery({
    queryKey: ["meetings", "recent", limit],
    queryFn: () => http.get<MeetingList>(`/meetings?limit=${limit}`),
    refetchInterval: (query) =>
      query.state.data?.items.some((m) => m.status === "processing" || m.status === "uploaded") ? 5000 : false,
  });
}

export function useMeeting(id: string) {
  return useQuery({
    queryKey: meetingKeys.detail(id),
    queryFn: () => http.get<MeetingDetail>(`/meetings/${id}`),
    refetchInterval: (query) => (query.state.data?.status === "processing" ? 4000 : false),
  });
}

export function useTranscript(id: string, version?: string | null, enabled = true) {
  return useQuery({
    queryKey: meetingKeys.transcript(id, version),
    queryFn: () => http.get<Transcript>(`/meetings/${id}/transcript${toQuery({ version })}`),
    enabled,
    staleTime: 60_000,
  });
}

export function useVersions(id: string, enabled = true) {
  return useQuery({
    queryKey: meetingKeys.versions(id),
    queryFn: () => http.get<TranscriptVersion[]>(`/meetings/${id}/versions`),
    enabled,
  });
}

export function usePeaks(id: string, enabled = true) {
  return useQuery({
    queryKey: meetingKeys.peaks(id),
    queryFn: () => http.get<Peaks>(`/meetings/${id}/peaks`),
    enabled,
    staleTime: Infinity,
  });
}

export function useAudioUrl(id: string, enabled = true) {
  return useQuery({
    queryKey: meetingKeys.audio(id),
    queryFn: () => http.get<AudioUrl>(`/meetings/${id}/audio`),
    enabled,
    staleTime: 8 * 60_000,
    refetchInterval: 8 * 60_000, // presigned URL lives 10 min
  });
}

export function useJob(id: string | null | undefined, live: boolean) {
  return useQuery({
    queryKey: meetingKeys.job(id ?? ""),
    queryFn: () => http.get<Job>(`/jobs/${id}`),
    enabled: !!id,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return live || status === "running" || status === "queued" ? 3000 : false;
    },
  });
}

export function useWorkerSystem(enabled: boolean) {
  return useQuery({ queryKey: meetingKeys.system, queryFn: () => http.get<WorkerSystem>("/jobs/system"), enabled, refetchInterval: 15_000 });
}

export function useUpdateMeeting(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Pick<Meeting, "title" | "team_id" | "visibility" | "platform" | "starts_at">>) =>
      http.patch<Meeting>(`/meetings/${id}`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: meetingKeys.detail(id) });
      qc.invalidateQueries({ queryKey: meetingKeys.all });
    },
  });
}

export function useDeleteMeeting() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => http.delete(`/meetings/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: meetingKeys.all }),
  });
}

export function useReprocess(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (from_stage: string) => http.post<Job>(`/meetings/${id}/reprocess`, { from_stage }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: meetingKeys.detail(id) });
      qc.invalidateQueries({ queryKey: meetingKeys.all });
    },
  });
}

export function useEditSegment(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ segmentId, text }: { segmentId: string; text: string }) =>
      http.patch<Transcript>(`/meetings/${id}/segments/${segmentId}`, { text }),
    onSuccess: (data) => {
      qc.setQueryData(meetingKeys.transcript(id, null), data);
      qc.invalidateQueries({ queryKey: meetingKeys.versions(id) });
      qc.invalidateQueries({ queryKey: meetingKeys.detail(id) });
    },
  });
}

export function useRestoreVersion(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (versionId: string) => http.post<TranscriptVersion>(`/meetings/${id}/versions/${versionId}/restore`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: meetingKeys.versions(id) });
      qc.invalidateQueries({ queryKey: meetingKeys.transcript(id, null) });
      qc.invalidateQueries({ queryKey: meetingKeys.detail(id) });
    },
  });
}

// --- Speakers -------------------------------------------------------------------------------

export function useSpeakers(meetingId: string, enabled = true) {
  return useQuery({
    queryKey: meetingKeys.speakers(meetingId),
    queryFn: () => http.get<Speaker[]>(`/meetings/${meetingId}/speakers`),
    enabled,
  });
}

/**
 * Speaker edits return the full speaker list. Every cached transcript version gets that list
 * patched in so the UI updates at once; the current version is then refetched in the background.
 * With `refetchAllVersions`, every cached version is refetched (segment speaker ids may differ).
 */
function useSpeakerMutation<TVars>(
  meetingId: string,
  fn: (vars: TVars) => Promise<Speaker[]>,
  { refetchAllVersions = false } = {},
) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (speakers) => {
      qc.setQueryData(meetingKeys.speakers(meetingId), speakers);
      // Patch the cached transcripts' speaker list without refetching words.
      qc.setQueriesData<Transcript>({ queryKey: meetingKeys.transcripts(meetingId) }, (old) =>
        old ? { ...old, speakers } : old,
      );
      qc.invalidateQueries({
        queryKey: refetchAllVersions ? meetingKeys.transcripts(meetingId) : meetingKeys.transcript(meetingId, null),
      });
    },
  });
}

export function useUpdateSpeaker(meetingId: string) {
  return useSpeakerMutation(
    meetingId,
    ({ speakerId, ...body }: { speakerId: string; display_name?: string; user_id?: string | null; clear_user?: boolean }) =>
      http.patch<Speaker[]>(`/meetings/${meetingId}/speakers/${speakerId}`, body),
  );
}

export function useMergeSpeaker(meetingId: string) {
  return useSpeakerMutation(meetingId, ({ speakerId, intoId }: { speakerId: string; intoId: string }) =>
    http.post<Speaker[]>(`/meetings/${meetingId}/speakers/${speakerId}/merge`, { into_id: intoId }),
  );
}

export function useUnmergeSpeaker(meetingId: string) {
  // A viewed older version must refetch its segments so their speaker ids split apart again.
  return useSpeakerMutation(
    meetingId,
    (speakerId: string) => http.post<Speaker[]>(`/meetings/${meetingId}/speakers/${speakerId}/unmerge`),
    { refetchAllVersions: true },
  );
}

// --- Meeting intelligence -------------------------------------------------------------------

/**
 * Current meeting notes; `null` means the meeting has none yet (404), which is not an error and
 * is not retried. The detail page refetches this when the latest job finishes.
 */
export function useIntelligence(meetingId: string, enabled = true) {
  return useQuery({
    queryKey: meetingKeys.intelligence(meetingId),
    queryFn: async (): Promise<Intelligence | null> => {
      try {
        return await http.get<Intelligence>(`/meetings/${meetingId}/intelligence`);
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }
    },
    enabled,
    staleTime: 60_000,
  });
}

export function useMeetingActionItems(meetingId: string, enabled = true) {
  return useQuery({
    queryKey: meetingKeys.actionItems(meetingId),
    queryFn: () => http.get<ActionItem[]>(`/meetings/${meetingId}/action-items`),
    enabled,
    staleTime: 60_000,
  });
}

export function useActionItems(filters: ActionItemFilters, enabled = true) {
  return useQuery({
    queryKey: actionItemKeys.list(filters),
    queryFn: () =>
      http.get<ActionItemList>(
        `/action-items${toQuery({
          status: filters.status,
          mine: filters.mine ? "true" : undefined,
          team_id: filters.team_id,
          limit: filters.limit,
          offset: filters.offset,
        })}`,
      ),
    enabled,
    placeholderData: (prev) => prev,
  });
}

type ActionItemVars = { meetingId: string; itemId: string } & ActionItemPatch;

/** Fields that can be shown before the server answers (owner/due names need the server). */
function optimisticPatch(vars: ActionItemVars): Partial<ActionItem> {
  const patch: Partial<ActionItem> = {};
  if (vars.status) patch.status = vars.status;
  if (vars.text !== undefined) patch.text = vars.text;
  if (vars.clear_owner) {
    patch.owner_user_id = null;
    patch.owner_user_name = null;
  }
  if (vars.clear_due) patch.due_date = null;
  else if (vars.due_date) patch.due_date = vars.due_date;
  return patch;
}

/**
 * Patches one action item everywhere it is cached: the meeting's notes (`intelligence.action_items`),
 * the meeting's own list, and every cross-meeting list. Status/text changes apply optimistically.
 */
export function useUpdateActionItem() {
  const qc = useQueryClient();
  const applyEverywhere = (meetingId: string, itemId: string, apply: (item: ActionItem) => ActionItem) => {
    const mapItem = (item: ActionItem) => (item.id === itemId ? apply(item) : item);
    qc.setQueryData<Intelligence | null>(meetingKeys.intelligence(meetingId), (old) =>
      old ? { ...old, action_items: old.action_items.map(mapItem) } : old,
    );
    qc.setQueryData<ActionItem[]>(meetingKeys.actionItems(meetingId), (old) => (old ? old.map(mapItem) : old));
    qc.setQueriesData<ActionItemList>({ queryKey: actionItemKeys.all }, (old) =>
      old ? { ...old, items: old.items.map(mapItem) } : old,
    );
  };
  return useMutation({
    mutationFn: ({ meetingId, itemId, ...body }: ActionItemVars) =>
      http.patch<ActionItem>(`/meetings/${meetingId}/action-items/${itemId}`, body),
    onMutate: async (vars) => {
      await Promise.all([
        qc.cancelQueries({ queryKey: meetingKeys.intelligence(vars.meetingId) }),
        qc.cancelQueries({ queryKey: meetingKeys.actionItems(vars.meetingId) }),
        qc.cancelQueries({ queryKey: actionItemKeys.all }),
      ]);
      const snapshot = {
        intelligence: qc.getQueryData<Intelligence | null>(meetingKeys.intelligence(vars.meetingId)),
        list: qc.getQueryData<ActionItem[]>(meetingKeys.actionItems(vars.meetingId)),
        cross: qc.getQueriesData<ActionItemList>({ queryKey: actionItemKeys.all }),
      };
      const patch = optimisticPatch(vars);
      applyEverywhere(vars.meetingId, vars.itemId, (item) => ({ ...item, ...patch }));
      return snapshot;
    },
    onError: (_err, vars, snapshot) => {
      if (!snapshot) return;
      qc.setQueryData(meetingKeys.intelligence(vars.meetingId), snapshot.intelligence);
      qc.setQueryData(meetingKeys.actionItems(vars.meetingId), snapshot.list);
      for (const [key, data] of snapshot.cross) qc.setQueryData(key, data);
    },
    onSuccess: (item, vars) => {
      // The server row carries resolved owner names; keep the list-only meeting fields.
      applyEverywhere(vars.meetingId, vars.itemId, (old) => ({
        ...item,
        meeting_title: item.meeting_title ?? old.meeting_title,
        meeting_starts_at: item.meeting_starts_at ?? old.meeting_starts_at,
      }));
    },
    onSettled: (_item, _err, vars) => {
      qc.invalidateQueries({ queryKey: meetingKeys.actionItems(vars.meetingId) });
      qc.invalidateQueries({ queryKey: actionItemKeys.all });
    },
  });
}

export function useRegenerateIntelligence(meetingId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => http.post<Job>(`/meetings/${meetingId}/intelligence/regenerate`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: meetingKeys.detail(meetingId) });
      qc.invalidateQueries({ queryKey: meetingKeys.all });
    },
  });
}

export function useCancelJob() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => http.post(`/jobs/${jobId}/cancel`),
    onSuccess: () => qc.invalidateQueries({ queryKey: meetingKeys.all }),
  });
}

export function useRetryJob() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (jobId: string) => http.post<Job>(`/jobs/${jobId}/retry`),
    onSuccess: () => qc.invalidateQueries({ queryKey: meetingKeys.all }),
  });
}
