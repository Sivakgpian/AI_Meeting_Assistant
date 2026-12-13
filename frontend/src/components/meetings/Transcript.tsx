import { memo, useEffect, useMemo, useRef, useState } from "react";
import { Check, Pencil, X } from "lucide-react";
import { findActiveWord, usePlayer } from "@/lib/player";
import type { Speaker, Transcript as TranscriptData, TranscriptSegment, User } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";
import { SpeakerChip, type SpeakerActions } from "@/components/meetings/SpeakerChip";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/input";

interface Flat {
  starts: Float32Array;
  ends: Float32Array;
  firstWord: Int32Array; // segment position -> first word idx
  lastWord: Int32Array;
}

function flatten(segments: TranscriptSegment[]): Flat {
  const total = segments.reduce((n, s) => n + s.words.length, 0);
  const starts = new Float32Array(total);
  const ends = new Float32Array(total);
  const firstWord = new Int32Array(segments.length);
  const lastWord = new Int32Array(segments.length);
  let k = 0;
  segments.forEach((seg, si) => {
    firstWord[si] = k;
    for (const w of seg.words) {
      starts[k] = w.s;
      ends[k] = w.e;
      k++;
    }
    lastWord[si] = k - 1;
  });
  return { starts, ends, firstWord, lastWord };
}

const SegmentRow = memo(function SegmentRow({
  segment,
  position,
  firstWord,
  lastWord,
  editable,
  highlight,
  onEdit,
  speaker,
  showSpeaker,
  speakers,
  allSpeakers,
  users,
  speakerActions,
}: {
  segment: TranscriptSegment;
  position: number;
  firstWord: number;
  lastWord: number;
  editable: boolean;
  highlight: string;
  onEdit: (segmentId: string, text: string) => Promise<void>;
  speaker: Speaker | undefined;
  showSpeaker: boolean;
  speakers: Speaker[];
  allSpeakers: Speaker[];
  users: User[];
  speakerActions: SpeakerActions;
}) {
  const seek = usePlayer((s) => s.seek);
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

  const matches = useMemo(() => (highlight ? highlight.toLowerCase() : null), [highlight]);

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
        "group grid grid-cols-[11rem_1fr] gap-3 rounded-md px-2 py-2 transition-colors",
        showSpeaker && position > 0 && "mt-2 border-t border-border pt-3",
        isActive ? "bg-primary-soft/60" : "hover:bg-bg-subtle",
      )}
    >
      <div className="min-w-0 self-start">
        {showSpeaker && speaker ? (
          <div className="mb-0.5">
            <SpeakerChip speaker={speaker} others={speakers.filter((o) => o.id !== speaker.id)} allSpeakers={allSpeakers} users={users} editable={editable} actions={speakerActions} />
          </div>
        ) : null}
        <div className="flex items-center gap-2">
          <button
            className="font-mono text-xs tabular-nums text-fg-subtle hover:text-primary"
            onClick={() => seek(segment.start_s)}
            title="Jump to this moment"
          >
            {formatDuration(segment.start_s)}
          </button>
          {segment.has_overlap ? <Badge variant="warning" className="px-1.5 py-0 text-[10px]">overlap</Badge> : null}
        </div>
      </div>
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
              ? segment.words
                  .map((w, i) => {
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
                  })
                  .reduce<React.ReactNode[]>((acc, el, i) => (i === 0 ? [el] : [...acc, " ", el]), [])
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
  resolveSpeaker,
  visibleSpeakers,
  allSpeakers,
  users,
  speakerActions,
  filterSpeakerId,
  className,
}: {
  transcript: TranscriptData;
  editable: boolean;
  highlight: string;
  onEdit: (segmentId: string, text: string) => Promise<void>;
  resolveSpeaker: (id: string | null) => Speaker | undefined;
  visibleSpeakers: Speaker[];
  allSpeakers: Speaker[];
  users: User[];
  speakerActions: SpeakerActions;
  filterSpeakerId: string | null;
  className?: string;
}) {
  const segments = useMemo(
    () =>
      filterSpeakerId
        ? transcript.segments.filter((s) => resolveSpeaker(s.speaker_id)?.id === filterSpeakerId)
        : transcript.segments,
    [transcript, filterSpeakerId, resolveSpeaker],
  );
  const flat = useMemo(() => flatten(segments), [segments]);
  const setActive = usePlayer((s) => s.setActiveWordIdx);

  useEffect(() => {
    // The flat arrays changed (filter toggled, other version): re-derive the active word in the new
    // index space right away, otherwise the stale index highlights and scrolls to an unrelated word.
    setActive(findActiveWord(flat.starts, flat.ends, usePlayer.getState().currentTime));
    const unsub = usePlayer.subscribe((state, prev) => {
      if (state.currentTime === prev.currentTime) return;
      setActive(findActiveWord(flat.starts, flat.ends, state.currentTime));
    });
    return unsub;
  }, [flat, setActive]);

  let prevSpeakerId: string | null | undefined = undefined;
  return (
    <div className={cn("space-y-0.5", className)}>
      {segments.length === 0 ? (
        <p className="p-4 text-center text-sm text-fg-muted">{filterSpeakerId ? "No lines for this speaker." : "This transcript has no text."}</p>
      ) : null}
      {segments.map((seg, i) => {
        const speaker = resolveSpeaker(seg.speaker_id);
        const showSpeaker = !!speaker && speaker.id !== prevSpeakerId;
        prevSpeakerId = speaker?.id ?? null;
        return (
          <SegmentRow
            key={seg.id}
            segment={seg}
            position={i}
            firstWord={flat.firstWord[i]}
            lastWord={flat.lastWord[i]}
            editable={editable}
            highlight={highlight}
            onEdit={onEdit}
            speaker={speaker}
            showSpeaker={showSpeaker}
            speakers={visibleSpeakers}
            allSpeakers={allSpeakers}
            users={users}
            speakerActions={speakerActions}
          />
        );
      })}
    </div>
  );
}
