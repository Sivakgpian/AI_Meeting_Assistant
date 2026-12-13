/**
 * Phase 4: full-text search and meeting exports.
 */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { API_BASE, ApiError, getAccessToken, http, parseError, refreshAccessToken } from "@/lib/api";
import type { MeetingStatus, Platform } from "@/lib/types";

export interface SnippetPart {
  text: string;
  hit: boolean;
}

export interface SegmentHit {
  segment_id: string;
  start_s: number;
  end_s: number;
  speaker_id: string | null;
  speaker_name: string | null;
  snippet: SnippetPart[];
  rank: number;
}

export interface MeetingHit {
  meeting_id: string;
  title: string;
  title_snippet: SnippetPart[];
  starts_at: string;
  duration_s: number | null;
  platform: Platform;
  status: MeetingStatus;
  team_id: string | null;
  team_name: string | null;
  score: number;
  segment_matches: number;
  notes_match: boolean;
  notes_snippet: SnippetPart[] | null;
  segments: SegmentHit[];
}

export interface SearchResponse {
  query: string;
  total_meetings: number;
  total_segments: number;
  limit: number;
  offset: number;
  took_ms: number;
  items: MeetingHit[];
}

export interface SearchParams {
  q: string;
  team_id?: string;
  speaker?: string;
  platform?: string;
  from?: string; // YYYY-MM-DD (local day)
  to?: string; // YYYY-MM-DD (local day, inclusive)
  offset?: number;
}

export const SEARCH_PAGE_SIZE = 20;

/** Local calendar day -> ISO instant bounds, so "from 1 Dec" means local midnight. */
function dayBound(day: string, end: boolean): string {
  const [y, m, d] = day.split("-").map(Number);
  const date = end ? new Date(y, m - 1, d, 23, 59, 59, 999) : new Date(y, m - 1, d, 0, 0, 0, 0);
  return date.toISOString();
}

export function searchQueryString(p: SearchParams): string {
  const qs = new URLSearchParams();
  qs.set("q", p.q);
  if (p.team_id) qs.set("team_id", p.team_id);
  if (p.speaker) qs.set("speaker", p.speaker);
  if (p.platform) qs.set("platform", p.platform);
  if (p.from) qs.set("from", dayBound(p.from, false));
  if (p.to) qs.set("to", dayBound(p.to, true));
  qs.set("limit", String(SEARCH_PAGE_SIZE));
  if (p.offset) qs.set("offset", String(p.offset));
  return qs.toString();
}

export function useSearch(params: SearchParams) {
  const q = params.q.trim();
  return useQuery({
    queryKey: ["search", { ...params, q }],
    queryFn: () => http.get<SearchResponse>(`/search?${searchQueryString({ ...params, q })}`),
    enabled: q.length > 0,
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });
}

/** `mm:ss`, or `h:mm:ss` from one hour on. */
export function clock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

// --- Exports ---------------------------------------------------------------------------------

export type ExportFormat = "txt" | "json" | "srt" | "vtt" | "docx" | "pdf";

export const EXPORT_FORMATS: { format: ExportFormat; label: string; hint: string; notes: boolean }[] = [
  { format: "pdf", label: "PDF", hint: "Notes and transcript, print-ready", notes: true },
  { format: "docx", label: "Word (.docx)", hint: "Editable document", notes: true },
  { format: "txt", label: "Plain text", hint: "[mm:ss] Speaker: text", notes: true },
  { format: "srt", label: "Subtitles (.srt)", hint: "Timed captions for video players", notes: false },
  { format: "vtt", label: "WebVTT (.vtt)", hint: "Timed captions for the web", notes: false },
  { format: "json", label: "JSON", hint: "Everything, with word timings", notes: true },
];

function filenameFrom(disposition: string | null, fallback: string): string {
  if (!disposition) return fallback;
  const star = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  if (star) {
    try {
      return decodeURIComponent(star[1]);
    } catch {
      /* fall through to the plain form */
    }
  }
  const plain = /filename="([^"]+)"/i.exec(disposition);
  return plain ? plain[1] : fallback;
}

/**
 * Download an export. The API needs the bearer token, so the file is fetched (with one silent
 * refresh on 401) and handed to the browser through an object URL.
 */
export async function downloadExport(
  meetingId: string,
  format: ExportFormat,
  opts: { notes: boolean; version?: string | null },
): Promise<string> {
  const qs = new URLSearchParams({ format, notes: String(opts.notes) });
  if (opts.version) qs.set("version", opts.version);
  const url = `${API_BASE}/meetings/${encodeURIComponent(meetingId)}/export?${qs.toString()}`;
  const doFetch = () => {
    const headers = new Headers({ "X-Requested-With": "MeetMind" });
    const token = getAccessToken();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    return fetch(url, { headers, credentials: "include" });
  };
  let res = await doFetch();
  if (res.status === 401 && (await refreshAccessToken())) res = await doFetch();
  if (!res.ok) throw await parseError(res);
  const blob = await res.blob();
  if (!blob.size) throw new ApiError(500, "empty_export", "The export was empty");
  const name = filenameFrom(res.headers.get("Content-Disposition"), `meeting.${format}`);
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 10_000);
  return name;
}
