import type { Speaker } from "@/lib/types";

/** Eight distinguishable hues that read in light and dark themes. */
const HUES = [262, 150, 30, 300, 200, 70, 340, 110];

export function speakerColor(index: number, dark = false) {
  const hue = HUES[((index % HUES.length) + HUES.length) % HUES.length];
  return dark ? `oklch(72% 0.15 ${hue})` : `oklch(55% 0.17 ${hue})`;
}

export function speakerSoft(index: number) {
  const hue = HUES[((index % HUES.length) + HUES.length) % HUES.length];
  return `oklch(from var(--bg-elevated) calc(l - 0.06) 0.06 ${hue} / 0.6)`;
}

/** Resolved (unmerged) speakers in first-appearance order, plus a lookup for any id. */
export function indexSpeakers(speakers: Speaker[]) {
  const byId = new Map(speakers.map((s) => [s.id, s]));
  const resolve = (id: string | null): Speaker | undefined => {
    let cur = id ? byId.get(id) : undefined;
    const seen = new Set<string>();
    while (cur && cur.merged_into_id && !seen.has(cur.id)) {
      seen.add(cur.id);
      cur = byId.get(cur.merged_into_id) ?? cur;
      if (cur.merged_into_id === null) break;
    }
    return cur;
  };
  const visible = speakers.filter((s) => !s.merged_into_id).sort((a, b) => a.order_index - b.order_index);
  return { byId, resolve, visible };
}

/** Speakers merged directly into `targetId`, in first-appearance order (the server flattens chains). */
export function mergedSources(speakers: Speaker[], targetId: string): Speaker[] {
  return speakers.filter((s) => s.merged_into_id === targetId).sort((a, b) => a.order_index - b.order_index);
}
