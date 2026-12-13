/** Voice profiles (Phase 6): consent, enrollment, deletion, admin listing. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { http } from "@/lib/api";

export interface VoiceProfile {
  id: string;
  status: "active" | "revoked";
  consent_given_at: string | null;
  consent_version: string | null;
  consent_current: boolean;
  retention_until: string | null;
  sample_count: number;
  enrollment_samples: number;
  confirmed_samples: number;
  embedding_model: string | null;
  created_at: string;
  updated_at: string;
}

export interface MyVoiceProfile {
  profile: VoiceProfile | null;
  consent: { version: string; text: string };
  retention_days: number;
  min_sample_s: number;
  max_sample_s: number;
  learn_from_confirmations: boolean;
  identification_enabled: boolean;
}

export interface EnrollResult {
  profile: VoiceProfile;
  speech_s: number;
  duration_s: number;
}

export interface AdminVoiceProfile extends VoiceProfile {
  user_id: string;
  user_name: string;
  user_email: string;
  user_active: boolean;
}

const voiceKeys = {
  me: ["voice-profile", "me"] as const,
  all: ["voice-profile", "all"] as const,
};

export function useMyVoiceProfile() {
  return useQuery({ queryKey: voiceKeys.me, queryFn: () => http.get<MyVoiceProfile>("/speaker-profiles/me") });
}

export function useGiveVoiceConsent() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (version: string) =>
      http.post<VoiceProfile>("/speaker-profiles/me/consent", { consent_text_version: version }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["voice-profile"] }),
  });
}

export function useEnrollVoice() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ blob, filename }: { blob: Blob; filename: string }) => {
      const form = new FormData();
      form.append("file", blob, filename);
      return http.post<EnrollResult>("/speaker-profiles/me/enroll", form, { raw: true });
    },
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["voice-profile"] }),
  });
}

export function useDeleteMyVoiceProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => http.delete<void>("/speaker-profiles/me"),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["voice-profile"] }),
  });
}

export function useVoiceProfiles() {
  return useQuery({ queryKey: voiceKeys.all, queryFn: () => http.get<AdminVoiceProfile[]>("/speaker-profiles") });
}

export function useDeleteVoiceProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => http.delete<void>(`/speaker-profiles/${id}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["voice-profile"] }),
  });
}

/** Best container the browser's MediaRecorder supports, with a matching file extension. */
export function pickRecorderFormat(): { mimeType: string | undefined; ext: string } {
  const candidates: Array<[string, string]> = [
    ["audio/webm;codecs=opus", "webm"],
    ["audio/webm", "webm"],
    ["audio/ogg;codecs=opus", "ogg"],
    ["audio/mp4", "m4a"],
  ];
  if (typeof MediaRecorder === "undefined") return { mimeType: undefined, ext: "webm" };
  for (const [mime, ext] of candidates) {
    if (MediaRecorder.isTypeSupported(mime)) return { mimeType: mime, ext };
  }
  return { mimeType: undefined, ext: "webm" };
}
