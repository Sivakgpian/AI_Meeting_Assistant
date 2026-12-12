import { memo, useEffect, useMemo, useRef, useState } from "react";
import { Check, Pencil, X } from "lucide-react";
import { findActiveWord, usePlayer } from "@/lib/player";
import type { Transcript as TranscriptData, TranscriptSegment } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/input";

interface Flat {
  starts: Float32Array;
  ends: Float32Array;
  segmentOfWord: Int32Array; // word idx -> segment position
  firstWord: Int32Array; // segment position -> first word idx
  lastWord: Int32Array;
}

function flatten(segments: TranscriptSegment[]): Flat {
  const total = segments.reduce((n, s) => n + s.words.length, 0);
  const starts = new Float32Array(total);
  const ends = new Float32Array(total);
  const segmentOfWord = new Int32Array(total);
  const firstWord = new Int32Array(segments.length);
  const lastWord = new Int32Array(segments.length);
  let k = 0;
  segments.forEach((seg, si) => {
    firstWord[si] = k;
    for (const w of seg.words) {
      starts[k] = w.s;
      ends[k] = w.e;
      segmentOfWord[k] = si;
      k++;
    }
    lastWord[si] = k - 1;
  });
  return { starts, ends, segmentOfWord, firstWord, lastWord };
}

const SegmentRow = memo(function SegmentRow({
  segment,
  position,
  firstWord,
  lastWord,
  editable,
  highlight,
  onEdit,
}: {
  segment: TranscriptSegment;
  position: number;
  firstWord: number;
  lastWord: number;
  editable: boolean;
  highlight: string;
  onEdit: (segmentId: string, text: string) => Promise<void>;
}) {
  const seek = usePlayer((s) => s.seek);
  // Only re-render when the active word enters/leaves this segment or moves within it.
  const activeLocal = usePlayer((s) =>
    s.activeWordIdx >= firstWord && s.activeWordIdx <= lastWord ? s.activeWordIdx - firstWord : -1,
  );
  const isActive = activeLocal >= 0;
  const ref = useRef<HTMLDivElement>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(segment.text);
  const [saving, setSaving] = useState(false);
  const autoFollow = usePlayer((s) => s.autoFollow);

  useEffect(() => {
    if (isActive && autoFollow && ref.current) {
      ref.current.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [isActive, autoFollow]);

  const matches = useMemo(() => {
    if (!highlight) return null;
    return highlight.toLowerCase();
  }, [highlight]);

  const save = async () => {
    setSaving(true);
    try {
      await onEdit(segment.id, draft);
      setEditing(false);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      ref={ref}
      data-segment={position}
      className={cn(
        "group grid grid-cols-[4.5rem_1fr] gap-3 rounded-md px-2 py-2 transition-colors",
        isActive ? "bg-primary-soft/60" : "hover:bg-bg-subtle",
      )}
    >
      <button
        className="self-start pt-0.5 text-left font-mono text-xs tabular-nums text-fg-subtle hover:text-primary"
        onClick={() => seek(segment.start_s)}
        title="Jump to this moment"
      >
        {formatDuration(segment.start_s)}
      </button>
      <div className="min-w-0">
        {editing ? (
          <div className="space-y-2">
            <Textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={3} autoFocus className="text-sm leading-6" />
            <div className="flex gap-2">
              <Button size="sm" onClick={() => void save()} loading={saving}>
                <Check /> Save as new version
              </Button>
              <Button size="sm" variant="ghost" onClick={() => { setEditing(false); setDraft(segment.text); }}>
                <X /> Cancel
              </Button>
            </div>
          </div>
        ) : (
          <p className="text-[15px] leading-7">
            {segment.words.length > 0
              ? segment.words.map((w, i) => {
                  const hit = matches ? w.t.toLowerCase().includes(matches) : false;
                  return (
                    <span
                      key={w.i}
                      onClick={() => seek(w.s)}
                      className={cn(
                        "cursor-pointer rounded-sm px-[1px] transition-colors hover:bg-primary-soft",
                        i === activeLocal && "bg-primary text-primary-fg",
                        hit && i !== activeLocal && "bg-warning-soft",
                        w.c !== null && w.c < 0.5 && "underline decoration-dotted decoration-warning",
                      )}
                      title={w.c !== null ? `confidence ${(w.c * 100).toFixed(0)}%` : undefined}
                    >
                      {w.t}
                    </span>
                  );
                }).reduce<React.ReactNode[]>((acc, el, i) => (i === 0 ? [el] : [...acc, " ", el]), [])
              : segment.text}
            {editable ? (
              <button
                className="ml-2 inline-flex align-middle text-fg-subtle opacity-0 transition-opacity hover:text-primary group-hover:opacity-100"
                onClick={() => setEditing(true)}
                aria-label="Edit segment"
                title="Edit text"
              >
                <Pencil className="size-3.5" />
              </button>
            ) : null}
          </p>
        )}
      </div>
    </div>
  );
});

export function TranscriptView({
  transcript,
  editable,
  highlight,
  onEdit,
  className,
}: {
  transcript: TranscriptData;
  editable: boolean;
  highlight: string;
  onEdit: (segmentId: string, text: string) => Promise<void>;
  className?: string;
}) {
  const flat = useMemo(() => flatten(transcript.segments), [transcript]);
  const setActive = usePlayer((s) => s.setActiveWordIdx);

  // Map the player's current time to the active word (cheap binary search per frame).
  useEffect(() => {
    const unsub = usePlayer.subscribe((state, prev) => {
      if (state.currentTime === prev.currentTime) return;
      setActive(findActiveWord(flat.starts, flat.ends, state.currentTime));
    });
    return unsub;
  }, [flat, setActive]);

  return (
    <div className={cn("space-y-0.5", className)}>
      {transcript.segments.map((seg, i) => (
        <SegmentRow
          key={seg.id}
          segment={seg}
          position={i}
          firstWord={flat.firstWord[i]}
          lastWord={flat.lastWord[i]}
          editable={editable}
          highlight={highlight}
          onEdit={onEdit}
        />
      ))}
    </div>
  );
}
