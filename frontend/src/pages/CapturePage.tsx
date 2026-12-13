import { useState } from "react";
import { Link } from "react-router";
import { AlertTriangle, Bot, CalendarClock, CheckCircle2, CircleDashed, Loader2, LogOut, Radio, Send, XCircle } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import {
  type BotSession,
  type BotStatus,
  looksLikeMeetingLink,
  useBots,
  useCaptureStatus,
  useCreateBot,
  useLeaveBot,
} from "@/lib/capture";
import { useTeams } from "@/lib/queries";
import type { Visibility } from "@/lib/types";
import { formatDate, relativeTime } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { PLATFORM_LABEL } from "@/components/meetings/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

const STATUS_LABEL: Record<BotStatus, string> = {
  scheduled: "Scheduled",
  joining: "Joining",
  in_meeting: "In meeting",
  recording: "Recording",
  leaving: "Leaving",
  processing: "Finishing recording",
  ended: "Fetching recording",
  completed: "Recording stored",
  failed: "Failed",
  cancelled: "Cancelled",
};

function BotStatusBadge({ status }: { status: BotStatus }) {
  const label = STATUS_LABEL[status] ?? status;
  switch (status) {
    case "recording":
      return <Badge variant="warning"><Radio className="size-3" /> {label}</Badge>;
    case "completed":
      return <Badge variant="success"><CheckCircle2 className="size-3" /> {label}</Badge>;
    case "failed":
      return <Badge variant="danger"><XCircle className="size-3" /> {label}</Badge>;
    case "cancelled":
      return <Badge><CircleDashed className="size-3" /> {label}</Badge>;
    case "scheduled":
      return <Badge variant="outline"><CalendarClock className="size-3" /> {label}</Badge>;
    default:
      return <Badge variant="info"><Loader2 className="size-3 animate-spin" /> {label}</Badge>;
  }
}

function BotRow({ bot }: { bot: BotSession }) {
  const leave = useLeaveBot();
  const toast = useToast();
  const canLeave = bot.is_active && ["scheduled", "joining", "in_meeting", "recording"].includes(bot.status);
  const onLeave = () =>
    leave.mutate(bot.id, {
      onSuccess: (b) => toast("success", b.status === "cancelled" ? "Bot cancelled" : "Bot is leaving", "The recording is fetched once the bot has left."),
      onError: (err) => toast("error", "Could not stop the bot", err instanceof ApiError ? err.message : undefined),
    });
  return (
    <li className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          {bot.meeting ? (
            <Link to={`/meetings/${bot.meeting.id}`} className="truncate font-medium hover:underline">
              {bot.meeting.title}
            </Link>
          ) : (
            <span className="font-medium">Meeting</span>
          )}
          <BotStatusBadge status={bot.status} />
        </div>
        <div className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-fg-muted">
          <span>{PLATFORM_LABEL[bot.platform] ?? bot.platform}</span>
          <span className="max-w-xs truncate" title={bot.normalized_url}>{bot.normalized_url}</span>
          <span title={formatDate(bot.created_at)}>
            {bot.join_at && bot.status === "scheduled" ? `joins ${relativeTime(bot.join_at)}` : `sent ${relativeTime(bot.created_at)}`}
          </span>
        </div>
        {bot.error ? (
          <p className={`mt-1 text-xs ${bot.status === "failed" ? "text-danger" : "text-warning"}`}>{bot.error}</p>
        ) : null}
      </div>
      <div className="flex shrink-0 gap-2">
        {bot.status === "completed" && bot.meeting ? (
          <Button asChild size="sm" variant="outline">
            <Link to={`/meetings/${bot.meeting.id}`}>Open meeting</Link>
          </Button>
        ) : null}
        {canLeave ? (
          <Button size="sm" variant="outline" onClick={onLeave} loading={leave.isPending}>
            <LogOut /> {bot.status === "scheduled" ? "Cancel" : "Leave meeting"}
          </Button>
        ) : null}
      </div>
    </li>
  );
}

export function CapturePage() {
  const user = useAuth((s) => s.user)!;
  const status = useCaptureStatus();
  const bots = useBots();
  const teams = useTeams();
  const create = useCreateBot();
  const toast = useToast();
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [teamId, setTeamId] = useState("");
  const [visibility, setVisibility] = useState<Visibility>("team");
  const [joinAt, setJoinAt] = useState("");
  const [error, setError] = useState<string | null>(null);

  const myTeams = (teams.data ?? []).filter((t) => t.my_role || user.is_org_admin);
  const configured = status.data?.configured ?? false;

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!looksLikeMeetingLink(url)) {
      setError("Paste a Google Meet, Microsoft Teams or Zoom join link.");
      return;
    }
    create.mutate(
      {
        meeting_url: url.trim(),
        title: title.trim() || undefined,
        team_id: teamId || undefined,
        visibility: teamId ? visibility : "private",
        join_at: joinAt ? new Date(joinAt).toISOString() : undefined,
      },
      {
        onSuccess: (bot) => {
          toast("success", bot.status === "scheduled" ? "Bot scheduled" : "Bot is joining", `It appears in the call as "${bot.bot_name}".`);
          setUrl("");
          setTitle("");
          setJoinAt("");
        },
        onError: (err) => setError(err instanceof ApiError ? err.message : "Could not send the bot"),
      },
    );
  };

  const items = bots.data?.items ?? [];
  const active = items.filter((b) => b.is_active);
  const past = items.filter((b) => !b.is_active);

  return (
    <>
      <PageHeader
        title="Capture a meeting"
        description="Send the notetaker bot to a Google Meet, Teams or Zoom call. It joins under a visible name, records audio, and the recording is transcribed here when the call ends."
      />
      {status.data && !configured ? (
        <Card className="mb-6 border-warning">
          <CardContent className="flex gap-3 p-4">
            <AlertTriangle className="mt-0.5 size-5 shrink-0 text-warning" />
            <div className="text-sm">
              <p className="font-medium">Bot capture is not configured on this server</p>
              <p className="mt-1 text-fg-muted">{status.data.reason}</p>
              <p className="mt-1 text-fg-muted">
                An administrator sets it up as described in docs/CAPTURE.md. Meanwhile you can{" "}
                <Link to="/record" className="text-primary hover:underline">record in the browser</Link> or{" "}
                <Link to="/upload" className="text-primary hover:underline">upload a recording</Link>.
              </p>
            </div>
          </CardContent>
        </Card>
      ) : null}
      {status.data && configured && !status.data.webhook_configured ? (
        <p className="mb-4 text-xs text-fg-muted">
          Webhooks are off ({status.data.webhook_reason}); bot status is refreshed by polling every {status.data.sync_interval_s} s.
        </p>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <Card>
          <CardHeader>
            <CardTitle>Bots</CardTitle>
            <CardDescription>Status refreshes every few seconds while a bot is active.</CardDescription>
          </CardHeader>
          <CardContent>
            {bots.isLoading ? (
              <PageLoader />
            ) : items.length === 0 ? (
              <EmptyState icon={Bot} title="No bots yet" description="Paste a meeting link to send the notetaker." />
            ) : (
              <>
                {active.length ? (
                  <>
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-fg-subtle">Active</h4>
                    <ul className="divide-y divide-border">{active.map((b) => <BotRow key={b.id} bot={b} />)}</ul>
                  </>
                ) : null}
                {past.length ? (
                  <>
                    <h4 className="mt-4 text-xs font-semibold uppercase tracking-wide text-fg-subtle">Finished</h4>
                    <ul className="divide-y divide-border">{past.map((b) => <BotRow key={b.id} bot={b} />)}</ul>
                  </>
                ) : null}
              </>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Send the bot</CardTitle>
            <CardDescription>
              {status.data ? <>It joins as <span className="font-medium text-fg">{status.data.bot_display_name}</span>.</> : " "}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="space-y-4">
              <Field label="Meeting link" htmlFor="meeting-url" error={error}>
                <Input
                  id="meeting-url"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://meet.google.com/abc-defg-hij"
                  autoComplete="off"
                  required
                />
              </Field>
              <Field label="Title" htmlFor="bot-title" hint="Optional; you can rename the meeting later.">
                <Input id="bot-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} placeholder="Weekly sync" />
              </Field>
              <Field label="Team" htmlFor="bot-team" hint={teamId ? undefined : "Without a team only you and org admins can see it."}>
                <Select id="bot-team" value={teamId} onChange={(e) => setTeamId(e.target.value)}>
                  <option value="">No team (private)</option>
                  {myTeams.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </Select>
              </Field>
              {teamId ? (
                <Field label="Visibility" htmlFor="bot-visibility">
                  <Select id="bot-visibility" value={visibility} onChange={(e) => setVisibility(e.target.value as Visibility)}>
                    <option value="team">Team members</option>
                    <option value="private">Only me and org admins</option>
                  </Select>
                </Field>
              ) : null}
              <Field label="Join at" htmlFor="bot-join" hint="Optional; leave empty to join now.">
                <Input id="bot-join" type="datetime-local" value={joinAt} onChange={(e) => setJoinAt(e.target.value)} />
              </Field>
              <p className="text-xs text-fg-muted">
                Tell participants the meeting is being recorded. The bot's name says so, and the consent notice is stored with the meeting.
              </p>
              <Button type="submit" className="w-full" disabled={!configured || !url.trim()} loading={create.isPending}>
                <Send /> Send bot
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
