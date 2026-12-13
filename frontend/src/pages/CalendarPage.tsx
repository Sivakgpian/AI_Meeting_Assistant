import { useMemo, useState } from "react";
import { Link } from "react-router";
import { AlertTriangle, CalendarClock, CalendarPlus, Bot, RefreshCw, Trash2, Video } from "lucide-react";
import { ApiError } from "@/lib/api";
import {
  type CalendarConnection,
  type CalendarEvent,
  type CalendarEventStatus,
  useAddCalendar,
  useCalendarEvents,
  useCalendars,
  useRemoveCalendar,
  useSendNotetaker,
  useSyncCalendar,
  useUpdateCalendar,
} from "@/lib/enterprise";
import { useTeams } from "@/lib/queries";
import { formatDate, relativeTime } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { Badge, type BadgeProps } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

const PLATFORM: Record<string, string> = { meet: "Google Meet", teams: "Teams", zoom: "Zoom" };

const STATUS: Record<CalendarEventStatus, { label: string; variant: BadgeProps["variant"] }> = {
  upcoming: { label: "Link found", variant: "info" },
  scheduled: { label: "Notetaker scheduled", variant: "success" },
  no_link: { label: "No meeting link", variant: "default" },
  cancelled: { label: "Cancelled", variant: "outline" },
  failed: { label: "Could not schedule", variant: "danger" },
};

function AddCalendarDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const add = useAddCalendar();
  const teams = useTeams();
  const toast = useToast();
  const [name, setName] = useState("Work calendar");
  const [url, setUrl] = useState("");
  const [autoJoin, setAutoJoin] = useState(true);
  const [teamId, setTeamId] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const res = await add.mutateAsync({ name: name.trim(), ics_url: url.trim(), auto_join: autoJoin, default_team_id: teamId || null });
      toast("success", "Calendar connected", `${res.events_found} event(s) in the next day, ${res.with_meeting_link} with a meeting link.`);
      setUrl("");
      onOpenChange(false);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not connect the calendar");
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Connect a calendar"
        description="Paste your calendar's secret iCal address. MeetMind reads it every 5 minutes and never writes to it."
        className="max-w-xl"
      >
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor="cal-name">
            <Input id="cal-name" required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
          </Field>
          <Field label="Secret iCal address" htmlFor="cal-url" error={error}>
            <Input id="cal-url" required placeholder="https://calendar.google.com/calendar/ical/…/private-…/basic.ics" value={url} onChange={(e) => setUrl(e.target.value)} aria-invalid={!!error} />
          </Field>
          <details className="rounded-md border border-border p-3 text-xs text-fg-muted">
            <summary className="cursor-pointer font-medium text-fg">Where do I find it?</summary>
            <ul className="mt-2 list-disc space-y-1 pl-4">
              <li><b>Google Calendar</b>: Settings → your calendar → Integrate calendar → “Secret address in iCal format”.</li>
              <li><b>Outlook / Microsoft 365</b>: Settings → Calendar → Shared calendars → Publish a calendar → “Can view all details” → copy the ICS link.</li>
              <li>Treat the address like a password: anyone with it can read your calendar. It is stored encrypted.</li>
            </ul>
          </details>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Save meetings to team" htmlFor="cal-team" hint="Optional; otherwise private to you.">
              <Select id="cal-team" value={teamId} onChange={(e) => setTeamId(e.target.value)}>
                <option value="">Private (only me)</option>
                {(teams.data ?? []).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
              </Select>
            </Field>
            <label className="flex cursor-pointer items-start gap-2.5 self-end rounded-md border border-border p-2.5 hover:bg-bg-subtle">
              <input type="checkbox" className="mt-0.5 size-4 accent-primary" checked={autoJoin} onChange={(e) => setAutoJoin(e.target.checked)} />
              <span>
                <span className="block text-sm font-medium">Auto-join meetings</span>
                <span className="block text-xs text-fg-muted">Send the notetaker to every Meet, Teams or Zoom meeting.</span>
              </span>
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
            <Button type="submit" loading={add.isPending}>Connect</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ConnectionRow({ conn }: { conn: CalendarConnection }) {
  const update = useUpdateCalendar();
  const remove = useRemoveCalendar();
  const sync = useSyncCalendar();
  const toast = useToast();
  const [confirm, setConfirm] = useState(false);

  const doSync = async () => {
    try {
      const res = await sync.mutateAsync(conn.id);
      toast("success", "Calendar refreshed", `${res.events_found} event(s), ${res.with_meeting_link} with a meeting link.`);
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Refresh failed");
    }
  };

  return (
    <li className="py-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{conn.name}</span>
            <span className="text-xs text-fg-subtle">{conn.url_host}</span>
            {conn.error ? <Badge variant="danger"><AlertTriangle className="size-3" /> Sync failing</Badge> : null}
          </div>
          <div className="mt-0.5 text-xs text-fg-muted">
            {conn.last_synced_at ? `Synced ${relativeTime(conn.last_synced_at)}` : "Not synced yet"} · {conn.upcoming_count} upcoming
          </div>
          {conn.error ? <div className="mt-1 text-xs text-danger">{conn.error}</div> : null}
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="size-4 accent-primary"
            checked={conn.auto_join}
            disabled={update.isPending}
            onChange={(e) => void update.mutateAsync({ id: conn.id, auto_join: e.target.checked }).catch(() => toast("error", "Could not update"))}
          />
          Auto-join
        </label>
        <Button size="sm" variant="ghost" onClick={() => void doSync()} loading={sync.isPending} aria-label="Refresh now"><RefreshCw /></Button>
        {confirm ? (
          <>
            <Button size="sm" variant="danger" loading={remove.isPending} onClick={() => void remove.mutateAsync(conn.id).then(() => toast("success", "Calendar removed"))}>Remove</Button>
            <Button size="sm" variant="ghost" onClick={() => setConfirm(false)}>Cancel</Button>
          </>
        ) : (
          <Button size="sm" variant="ghost" onClick={() => setConfirm(true)} aria-label="Remove calendar"><Trash2 /></Button>
        )}
      </div>
    </li>
  );
}

function EventRow({ event, connName }: { event: CalendarEvent; connName: string | undefined }) {
  const send = useSendNotetaker();
  const toast = useToast();
  const status = STATUS[event.status];
  const live = new Date(event.starts_at).getTime() <= Date.now() && new Date(event.ends_at).getTime() > Date.now();
  const canSend = !!event.meeting_url && (event.status === "upcoming" || event.status === "failed") && new Date(event.ends_at).getTime() > Date.now();

  const doSend = async () => {
    try {
      await send.mutateAsync(event.id);
      toast("success", "Notetaker scheduled", "It joins when the meeting starts.");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not schedule the notetaker");
    }
  };

  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-1 py-3">
      <div className="w-28 shrink-0 text-sm tabular-nums">
        <div className="font-medium">{formatDate(event.starts_at, { dateStyle: undefined, timeStyle: "short" })}</div>
        <div className="text-xs text-fg-muted">{formatDate(event.starts_at, { dateStyle: "medium", timeStyle: undefined })}</div>
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{event.title}</span>
          {live ? <Badge variant="warning">Now</Badge> : null}
          <Badge variant={status.variant}>{status.label}</Badge>
        </div>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-fg-muted">
          {event.platform ? <span className="inline-flex items-center gap-1"><Video className="size-3" /> {PLATFORM[event.platform] ?? event.platform}</span> : null}
          {connName ? <span>· {connName}</span> : null}
          {event.error ? <span className="text-danger">· {event.error}</span> : null}
        </div>
      </div>
      {event.meeting_id ? (
        <Button size="sm" variant="ghost" asChild>
          <Link to={`/meetings/${event.meeting_id}`}>Open meeting</Link>
        </Button>
      ) : null}
      {canSend ? (
        <Button size="sm" variant="outline" onClick={() => void doSend()} loading={send.isPending}>
          <Bot /> Send notetaker
        </Button>
      ) : null}
    </li>
  );
}

export function CalendarPage() {
  const calendars = useCalendars();
  const events = useCalendarEvents();
  const [open, setOpen] = useState(false);
  const conns = calendars.data ?? [];
  const names = useMemo(() => new Map(conns.map((c) => [c.id, c.name])), [conns]);
  const visible = (events.data ?? []).filter((e) => e.status !== "cancelled");

  return (
    <>
      <PageHeader
        title="Calendar"
        description="Connect your calendar and the notetaker joins your online meetings automatically."
        actions={<Button onClick={() => setOpen(true)}><CalendarPlus /> Connect calendar</Button>}
      />
      {calendars.isLoading ? (
        <PageLoader />
      ) : conns.length === 0 ? (
        <EmptyState
          icon={CalendarClock}
          title="No calendar connected"
          description="Paste the secret iCal address of your Google or Outlook calendar. Meetings with a Meet, Teams or Zoom link get the notetaker."
          action={<Button onClick={() => setOpen(true)}><CalendarPlus /> Connect calendar</Button>}
        />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[1fr_1.6fr]">
          <Card className="self-start">
            <CardHeader>
              <CardTitle>Calendars</CardTitle>
              <CardDescription>Checked every 5 minutes. The notetaker joins auto-join meetings when they start.</CardDescription>
            </CardHeader>
            <CardContent>
              <ul className="divide-y divide-border">
                {conns.map((c) => <ConnectionRow key={c.id} conn={c} />)}
              </ul>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Next 24 hours</CardTitle>
              <CardDescription>Meetings found in your calendars.</CardDescription>
            </CardHeader>
            <CardContent>
              {events.isLoading ? (
                <PageLoader />
              ) : visible.length === 0 ? (
                <p className="text-sm text-fg-muted">No meetings in the next 24 hours.</p>
              ) : (
                <ul className="divide-y divide-border">
                  {visible.map((e) => <EventRow key={e.id} event={e} connName={conns.length > 1 ? names.get(e.connection_id) : undefined} />)}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>
      )}
      <AddCalendarDialog open={open} onOpenChange={setOpen} />
    </>
  );
}
