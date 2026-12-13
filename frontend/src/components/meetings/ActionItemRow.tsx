import { useState } from "react";
import { Link } from "react-router";
import { CalendarClock, CheckSquare, MoreHorizontal, RotateCcw, UserRound, XCircle } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useUpdateActionItem } from "@/lib/queries";
import type { ActionItem, ActionItemPatch, User } from "@/lib/types";
import { cn, formatDate, formatDay } from "@/lib/utils";
import { EvidenceChip } from "@/components/meetings/EvidenceChip";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

export function ownerLabel(item: ActionItem) {
  return item.owner_user_name ?? item.owner_name ?? null;
}

export function dueLabel(item: ActionItem) {
  if (item.due_date) return formatDay(item.due_date);
  return item.due_text;
}

/**
 * One action item. Any viewer may toggle it, dismiss it, assign an owner (when `users` is given)
 * or set a due date. With `onSeek` the evidence chip seeks the player on this page; otherwise it
 * deep-links to the meeting.
 */
export function ActionItemRow({
  item,
  users,
  onSeek,
  showMeeting = false,
  className,
}: {
  item: ActionItem;
  users?: User[];
  onSeek?: (t: number) => void;
  showMeeting?: boolean;
  className?: string;
}) {
  const update = useUpdateActionItem();
  const toast = useToast();
  const [assignOpen, setAssignOpen] = useState(false);
  const [dueOpen, setDueOpen] = useState(false);
  const [userId, setUserId] = useState(item.owner_user_id ?? "");
  const [due, setDue] = useState(item.due_date ?? "");
  const [busy, setBusy] = useState(false);

  const done = item.status === "done";
  const dismissed = item.status === "dismissed";
  const owner = ownerLabel(item);
  const dueText = dueLabel(item);

  const patch = async (body: ActionItemPatch, okMessage?: string) => {
    setBusy(true);
    try {
      await update.mutateAsync({ meetingId: item.meeting_id, itemId: item.id, ...body });
      if (okMessage) toast("success", okMessage);
      return true;
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not update the action item");
      return false;
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className={cn("flex items-start gap-3 py-3", className)}>
      <input
        type="checkbox"
        className="mt-1.5 size-4 shrink-0 accent-[var(--primary)]"
        checked={done}
        disabled={busy}
        onChange={(e) => void patch({ status: e.target.checked ? "done" : "open" })}
        aria-label={`${done ? "Reopen" : "Mark done"}: ${item.text}`}
      />
      <div className="min-w-0 flex-1">
        <div className={cn("text-sm leading-6", done && "text-fg-muted line-through", dismissed && "text-fg-subtle")}>{item.text}</div>
        {showMeeting && item.meeting_title ? (
          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-fg-muted">
            <Link to={`/meetings/${item.meeting_id}`} className="truncate font-medium text-primary hover:underline">
              {item.meeting_title}
            </Link>
            {item.meeting_starts_at ? <span className="text-fg-subtle">{formatDate(item.meeting_starts_at, { timeStyle: undefined })}</span> : null}
          </div>
        ) : null}
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
          <span className="inline-flex items-center gap-1">
            <UserRound className="size-3.5 text-fg-subtle" />
            {owner ?? <span className="text-fg-subtle">Unassigned</span>}
            {users ? (
              <button
                type="button"
                className="ml-1 rounded-sm text-primary hover:underline focus-visible:ring-2 focus-visible:ring-ring/40"
                onClick={() => { setUserId(item.owner_user_id ?? ""); setAssignOpen(true); }}
              >
                {owner ? "Change" : "Assign to…"}
              </button>
            ) : null}
          </span>
          {dueText ? (
            <span className="inline-flex items-center gap-1" title={item.due_date && item.due_text ? `Said as: ${item.due_text}` : undefined}>
              <CalendarClock className="size-3.5 text-fg-subtle" /> due {dueText}
            </span>
          ) : null}
          <EvidenceChip quote={item.evidence_quote} startS={item.evidence_start_s} verified={item.verified} onSeek={onSeek} meetingId={onSeek ? undefined : item.meeting_id} />
          {dismissed ? <Badge variant="outline">dismissed</Badge> : null}
        </div>
      </div>
      <Dropdown>
        <DropdownTrigger asChild>
          <Button variant="ghost" size="icon-sm" aria-label={`Actions for: ${item.text}`} disabled={busy}>
            <MoreHorizontal />
          </Button>
        </DropdownTrigger>
        <DropdownContent className="w-52">
          <DropdownLabel>Action item</DropdownLabel>
          {done ? (
            <DropdownItem onSelect={() => void patch({ status: "open" })}><RotateCcw /> Reopen</DropdownItem>
          ) : (
            <DropdownItem onSelect={() => void patch({ status: "done" })}><CheckSquare /> Mark done</DropdownItem>
          )}
          {dismissed ? (
            <DropdownItem onSelect={() => void patch({ status: "open" }, "Action item restored")}><RotateCcw /> Restore</DropdownItem>
          ) : (
            <DropdownItem onSelect={() => void patch({ status: "dismissed" }, "Action item dismissed")}><XCircle /> Dismiss</DropdownItem>
          )}
          <DropdownSeparator />
          {users ? <DropdownItem onSelect={() => { setUserId(item.owner_user_id ?? ""); setAssignOpen(true); }}><UserRound /> Assign to…</DropdownItem> : null}
          <DropdownItem onSelect={() => { setDue(item.due_date ?? ""); setDueOpen(true); }}><CalendarClock /> Set due date…</DropdownItem>
        </DropdownContent>
      </Dropdown>

      {users ? (
        <Dialog open={assignOpen} onOpenChange={setAssignOpen}>
          <DialogContent title="Assign this action item" description={item.owner_name && !item.owner_user_id ? `The notes name “${item.owner_name}” as the owner.` : undefined}>
            <form
              className="space-y-4"
              onSubmit={(e) => {
                e.preventDefault();
                void patch(userId ? { owner_user_id: userId } : { clear_owner: true }, userId ? "Owner assigned" : "Owner cleared").then((ok) => ok && setAssignOpen(false));
              }}
            >
              <Field label="Owner" htmlFor={`ai-owner-${item.id}`}>
                <Select id={`ai-owner-${item.id}`} value={userId} onChange={(e) => setUserId(e.target.value)}>
                  <option value="">Nobody</option>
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
      ) : null}

      <Dialog open={dueOpen} onOpenChange={setDueOpen}>
        <DialogContent title="Set a due date" description={item.due_text ? `Said in the meeting as “${item.due_text}”.` : undefined}>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void patch(due ? { due_date: due } : { clear_due: true }, due ? "Due date set" : "Due date cleared").then((ok) => ok && setDueOpen(false));
            }}
          >
            <Field label="Due date" htmlFor={`ai-due-${item.id}`} hint="Leave empty to clear the date.">
              <Input id={`ai-due-${item.id}`} type="date" value={due} onChange={(e) => setDue(e.target.value)} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setDueOpen(false)}>Cancel</Button>
              <Button type="submit" loading={busy}>Save</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </li>
  );
}
