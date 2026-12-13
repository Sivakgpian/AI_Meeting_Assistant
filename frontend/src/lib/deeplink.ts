/**
 * Meeting deep links: /meetings/{id}?t=<seconds> (also accepts mm:ss or h:mm:ss).
 * The transcript is scrolled to the moment as soon as it renders (even without audio) and the
 * player seeks once the audio metadata is loaded. Each link is applied once, so refetching the
 * audio URL or the transcript later does not jump back.
 */
import { useEffect, useRef } from "react";
import { usePlayer } from "@/lib/player";

export function parseDeepLinkTime(raw: string | null | undefined): number | null {
  if (!raw) return null;
  const value = raw.trim();
  if (/^\d+(\.\d+)?$/.test(value)) return Number(value);
  const parts = value.split(":");
  if (parts.length >= 2 && parts.length <= 3 && parts.every((p) => /^\d+(\.\d+)?$/.test(p))) {
    return parts.map(Number).reduce((acc, n) => acc * 60 + n, 0);
  }
  return null;
}

/** Index of the last segment starting at or before `t` (0 when `t` precedes everything). */
export function segmentIndexAt(starts: readonly number[], t: number): number {
  let lo = 0;
  let hi = starts.length - 1;
  if (hi < 0 || t < starts[0]) return 0;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (starts[mid] <= t) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

/**
 * Links carry times rounded to 0.01 s (search results) or whole seconds typed by hand. Nudge the
 * target slightly forward so a link to a segment's start never resolves to the line before it.
 */
export const DEEP_LINK_EPSILON_S = 0.01;

/** Deep-link value for a moment: seconds with at most two decimals ("754.25"). */
export function deepLinkValue(seconds: number): string {
  return String(Math.max(0, Math.round(seconds * 100) / 100));
}

export function useDeepLinkSeek(
  meetingId: string,
  raw: string | null,
  opts: { segmentStarts: readonly number[] | null; hasAudio: boolean },
) {
  const parsed = parseDeepLinkTime(raw);
  const time = parsed === null ? null : parsed + DEEP_LINK_EPSILON_S;
  const key = parsed === null ? null : `${meetingId}@${parsed}`;
  const duration = usePlayer((s) => s.duration);
  const scrolledFor = useRef<string | null>(null);
  const seekedFor = useRef<string | null>(null);
  const { segmentStarts, hasAudio } = opts;

  useEffect(() => {
    if (key === null || time === null || !segmentStarts || scrolledFor.current === key) return;
    scrolledFor.current = key;
    // Highlight the word at that time (the transcript derives its active word from currentTime).
    usePlayer.getState().setCurrentTime(time);
    const idx = segmentIndexAt(segmentStarts, time);
    requestAnimationFrame(() => {
      document.querySelector(`[data-segment="${idx}"]`)?.scrollIntoView({ block: "center" });
    });
  }, [key, time, segmentStarts]);

  useEffect(() => {
    if (key === null || time === null || !hasAudio || duration <= 0 || seekedFor.current === key) return;
    seekedFor.current = key;
    usePlayer.getState().seek(Math.min(time, Math.max(0, duration - 0.25)));
  }, [key, time, hasAudio, duration]);
}
