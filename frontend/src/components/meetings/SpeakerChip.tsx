import { useEffect, useState } from "react";
import { Check, GitMerge, Pencil, Undo2, UserRound, X } from "lucide-react";
import { mergedSources, speakerColor } from "@/lib/speakers";
import type { Speaker, User } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";

export function SpeakerDot({ index, className }: { index: number; className?: string }) {
  return (
    <span
      className={cn("inline-block size-2.5 shrink-0 rounded-full", className)}
      style={{ background: speakerColor(index) }}
      aria-hidden
    />
  );
}

export interface SpeakerActions {
  rename: (speakerId: string, name: string) => Promise<void>;
  assign: (speakerId: string, userId: string | null) => Promise<void>;
  merge: (speakerId: string, intoId: string) => Promise<void>;
  unmerge: (speakerId: string) => Promise<void>;
}

export function SpeakerChip({
  speaker,
  others,
  allSpeakers,
  users,
  editable,
  actions,
  size = "sm",
  active,
  onToggleFilter,
}: {
  speaker: Speaker;
  /** Visible (unmerged) speakers other than this one: merge targets. */
  others: Speaker[];
  /** Every speaker row of the transcript, merged ones included: source of the "Undo merge" items. */
  allSpeakers: Speaker[];
  users: User[];
  editable: boolean;
  actions: SpeakerActions;
  size?: "sm" | "md";
  active?: boolean;
  onToggleFilter?: () => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(speaker.display_name);
  const [assignOpen, setAssignOpen] = useState(false);
  const [mergeOpen, setMergeOpen] = useState(false);
  const [userId, setUserId] = useState(speaker.user_id ?? "");
  const [intoId, setIntoId] = useState("");
  const [busy, setBusy] = useState(false);

  // The name may change elsewhere (rename or assign from another chip), and a keyed row can be
  // handed a different speaker; keep the rename draft in step so Rename never prefills a stale name.
  useEffect(() => {
    setName(speaker.display_name);
  }, [speaker.id, speaker.display_name]);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };

  const merged = mergedSources(allSpeakers, speaker.id);
  // Inside the dropdown trigger a click opens the menu, so the filter toggle lives in the menu
  // instead of on the chip; a plain (non-editable) chip keeps click-to-filter.
  const toggleOnClick = editable ? undefined : onToggleFilter;

  const chip = (
    <span
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 rounded-full border px-2 font-medium leading-6",
        size === "sm" ? "text-xs" : "text-sm",
        active ? "border-transparent text-white" : "border-border bg-bg-elevated text-fg",
        (editable || onToggleFilter) && "cursor-pointer hover:border-border-strong",
      )}
      style={active ? { background: speakerColor(speaker.color_index) } : undefined}
      onClick={toggleOnClick}
      title={speaker.user_name ? `${speaker.display_name} (${speaker.user_name})` : speaker.display_name}
    >
      {!active ? <SpeakerDot index={speaker.color_index} /> : null}
      <span className="truncate">{speaker.display_name}</span>
      {speaker.source === "voiceprint" && speaker.confidence != null ? (
        <span
          className={cn(
            "shrink-0 rounded-full px-1.5 text-[10px] font-medium leading-4",
            active ? "bg-white/25 text-white" : "bg-primary-soft text-primary",
          )}
          title="Identified from an enrolled voice profile (cosine similarity). Assign or rename to correct it."
        >
          voice match {Math.round(speaker.confidence * 100)}%
        </span>
      ) : null}
    </span>
  );

  if (renaming) {
    return (
      <form
        className="flex items-center gap-1"
        onSubmit={(e) => {
          e.preventDefault();
          void run(() => actions.rename(speaker.id, name.trim() || speaker.display_name)).then(() => setRenaming(false));
        }}
      >
        <Input value={name} onChange={(e) => setName(e.target.value)} className="h-7 w-40 text-xs" autoFocus maxLength={200} />
        <Button type="submit" size="icon-sm" variant="ghost" loading={busy} aria-label="Save name"><Check /></Button>
        <Button type="button" size="icon-sm" variant="ghost" onClick={() => { setRenaming(false); setName(speaker.display_name); }} aria-label="Cancel"><X /></Button>
      </form>
    );
  }

  if (!editable) return chip;

  return (
    <>
      <Dropdown>
        <DropdownTrigger asChild>
          <button className="max-w-full rounded-full text-left" aria-label={`Speaker ${speaker.display_name}: options`}>{chip}</button>
        </DropdownTrigger>
        <DropdownContent align="start" className="w-56">
          <DropdownLabel>{speaker.display_name}{speaker.user_name ? ` · ${speaker.user_name}` : ""}</DropdownLabel>
          {onToggleFilter ? <DropdownItem onSelect={onToggleFilter}>{active ? "Show everyone" : "Show only this speaker"}</DropdownItem> : null}
          <DropdownSeparator />
          <DropdownItem onSelect={() => { setName(speaker.display_name); setRenaming(true); }}><Pencil /> Rename</DropdownItem>
          <DropdownItem onSelect={() => { setUserId(speaker.user_id ?? ""); setAssignOpen(true); }}><UserRound /> Assign to a person</DropdownItem>
          {others.length > 0 ? <DropdownItem onSelect={() => { setIntoId(others[0]?.id ?? ""); setMergeOpen(true); }}><GitMerge /> Merge into another speaker</DropdownItem> : null}
          {merged.length > 0 ? <DropdownSeparator /> : null}
          {merged.map((s) => (
            <DropdownItem key={s.id} onSelect={() => void run(() => actions.unmerge(s.id))}>
              <Undo2 /> <span className="truncate">Undo merge of {s.display_name}</span>
            </DropdownItem>
          ))}
        </DropdownContent>
      </Dropdown>

      <Dialog open={assignOpen} onOpenChange={setAssignOpen}>
        <DialogContent title="Assign speaker to a person" description="The speaker takes that person's name. Useful for action items later.">
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void run(() => actions.assign(speaker.id, userId || null)).then(() => setAssignOpen(false));
            }}
          >
            <Field label="Person" htmlFor={`assign-${speaker.id}`}>
              <Select id={`assign-${speaker.id}`} value={userId} onChange={(e) => setUserId(e.target.value)}>
                <option value="">Nobody (keep the name only)</option>
                {users.map((u) => (
                  <option key={u.id} value={u.id}>{u.name} ({u.email})</option>
                ))}
              </Select>
            </Field>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setAssignOpen(false)}>Cancel</Button>
              <Button type="submit" loading={busy}>Assign</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={mergeOpen} onOpenChange={setMergeOpen}>
        <DialogContent title={`Merge "${speaker.display_name}" into…`} description="Use this when the diarizer split one person into two speakers. You can undo it later.">
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (!intoId) return;
              void run(() => actions.merge(speaker.id, intoId)).then(() => setMergeOpen(false));
            }}
          >
            <Field label="Keep this speaker" htmlFor={`merge-${speaker.id}`}>
              <Select id={`merge-${speaker.id}`} value={intoId} onChange={(e) => setIntoId(e.target.value)}>
                {others.map((o) => (
                  <option key={o.id} value={o.id}>{o.display_name}</option>
                ))}
              </Select>
            </Field>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setMergeOpen(false)}>Cancel</Button>
              <Button type="submit" loading={busy}><GitMerge /> Merge</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
