import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { http } from "@/lib/api";

export interface GlossaryTerm {
  id: string;
  term: string;
  aliases: string[];
  case_sensitive: boolean;
  team_id: string | null;
  team_name: string | null;
  created_by_user_id: string | null;
  created_at: string;
  updated_at: string;
  can_edit: boolean;
}

export interface GlossaryList {
  items: GlossaryTerm[];
  can_edit_org: boolean;
  editable_team_ids: string[];
}

export interface GlossaryTermInput {
  term: string;
  aliases: string[];
  case_sensitive: boolean;
  team_id?: string | null;
}

export interface GlossaryImportResult {
  created: number;
  updated: number;
  unchanged: number;
  errors: string[];
}

export const glossaryKeys = {
  all: ["glossary"] as const,
};

export function useGlossary() {
  return useQuery({ queryKey: glossaryKeys.all, queryFn: () => http.get<GlossaryList>("/glossary") });
}

export function useCreateTerm() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: GlossaryTermInput) => http.post<GlossaryTerm>("/glossary", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: glossaryKeys.all }),
  });
}

export function useUpdateTerm() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string } & Partial<Omit<GlossaryTermInput, "team_id">>) =>
      http.patch<GlossaryTerm>(`/glossary/${id}`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: glossaryKeys.all }),
  });
}

export function useDeleteTerm() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => http.delete<{ message: string }>(`/glossary/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: glossaryKeys.all }),
  });
}

export function useImportTerms() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { csv: string; team_id: string | null }) =>
      http.post<GlossaryImportResult>("/glossary/import", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: glossaryKeys.all }),
  });
}

/** "a, b; c" or one alias per line -> ["a", "b", "c"] (blank entries dropped). */
export function parseAliases(text: string): string[] {
  return text
    .split(/[\n,;|]/)
    .map((s) => s.trim())
    .filter(Boolean);
}
