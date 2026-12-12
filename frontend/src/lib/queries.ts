import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { http } from "@/lib/api";
import type {
  AuditEntry,
  Health,
  Invite,
  Page,
  SetupStatus,
  Team,
  TeamMember,
  TeamRole,
  User,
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
