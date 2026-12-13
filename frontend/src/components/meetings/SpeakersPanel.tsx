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
  className,
}: {
  speakers: Speaker[]; // visible (unmerged) speakers
  allSpeakers: Speaker[]; // every row, merged ones included, so a chip can offer "Undo merge"
  users: User[];
  editable: boolean;
  actions: SpeakerActions;
  filter: string | null;
  onToggleFilter: (id: string) => void;
  className?: string;
}) {
  const total = speakers.reduce((n, s) => n + s.talk_time_s, 0) || 1;
  return (
    <Card className={className}>
      <CardContent className="p-4">
        <div className="mb-3 flex items-center gap-2 text-sm font-medium">
          <Users className="size-4 text-fg-muted" /> Speakers
          <span className="text-fg-subtle">· {speakers.length}</span>
          {editable ? <span className="ml-auto text-xs font-normal text-fg-subtle">Click a name to rename, assign, or merge</span> : null}
        </div>
        <ul className="grid gap-x-6 gap-y-2 sm:grid-cols-2">
          {speakers.map((s) => {
            const share = s.talk_time_s / total;
            return (
              <li key={s.id} className={cn("flex items-center gap-3", filter && filter !== s.id && "opacity-50")}>
                <div className="w-44 shrink-0">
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
                <div className="w-28 shrink-0 text-right text-xs tabular-nums text-fg-muted" title={`${s.word_count} words in ${s.segment_count} turns`}>
                  {formatDuration(s.talk_time_s)} · {Math.round(share * 100)}%
                </div>
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}
