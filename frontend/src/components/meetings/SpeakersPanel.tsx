import { Users } from "lucide-react";
import { speakerColor } from "@/lib/speakers";
import type { Speaker, User } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";
import { SpeakerChip, type SpeakerActions } from "@/components/meetings/SpeakerChip";
import { Card, CardContent } from "@/components/ui/card";

export function SpeakersPanel({
  speakers,
  allSpeakers,
  users,
  editable,
  actions,
  filter,
  onToggleFilter,
  summaries,
  compact = false,
  className,
}: {
  speakers: Speaker[]; // visible (unmerged) speakers
  allSpeakers: Speaker[]; // every row, merged ones included, so a chip can offer "Undo merge"
  users: User[];
  editable: boolean;
  actions: SpeakerActions;
  filter: string | null;
  onToggleFilter: (id: string) => void;
  /** Per-speaker summaries from the meeting notes, keyed by speaker id. */
  summaries?: Record<string, string>;
  /** Single column without its own card: for a narrow side panel. */
  compact?: boolean;
  className?: string;
}) {
  const total = speakers.reduce((n, s) => n + s.talk_time_s, 0) || 1;
  const body = (
    <>
      <div className="mb-3 flex items-center gap-2 text-sm font-medium">
        <Users className="size-4 text-fg-muted" /> Speakers
        <span className="text-fg-subtle">· {speakers.length}</span>
        {editable ? <span className="ml-auto text-xs font-normal text-fg-subtle">Click a name to rename, assign, or merge</span> : null}
      </div>
      <ul className={cn("grid gap-x-6", compact ? "gap-y-3" : "gap-y-2 sm:grid-cols-2")}>
        {speakers.map((s) => {
          const share = s.talk_time_s / total;
          const summary = summaries?.[s.id];
          return (
            <li key={s.id} className={cn(filter && filter !== s.id && "opacity-50")}>
              <div className="flex items-center gap-3">
                <div className={cn("shrink-0", compact ? "w-36" : "w-44")}>
                  <SpeakerChip
                    speaker={s}
                    others={speakers.filter((o) => o.id !== s.id)}
                    allSpeakers={allSpeakers}
                    users={users}
                    editable={editable}
                    actions={actions}
                    active={filter === s.id}
                    onToggleFilter={() => onToggleFilter(s.id)}
                  />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="h-2 overflow-hidden rounded-full bg-bg-subtle">
                    <div className="h-full rounded-full" style={{ width: `${Math.max(2, share * 100)}%`, background: speakerColor(s.color_index) }} />
                  </div>
                </div>
                <div className={cn("shrink-0 text-right text-xs tabular-nums text-fg-muted", compact ? "w-24" : "w-28")} title={`${s.word_count} words in ${s.segment_count} turns`}>
                  {formatDuration(s.talk_time_s)} · {Math.round(share * 100)}%
                </div>
              </div>
              {summary ? <p className="mt-1 text-sm leading-6 text-fg-muted">{summary}</p> : null}
            </li>
          );
        })}
      </ul>
    </>
  );
  if (compact) return <div className={className}>{body}</div>;
  return (
    <Card className={className}>
      <CardContent className="p-4">{body}</CardContent>
    </Card>
  );
}
