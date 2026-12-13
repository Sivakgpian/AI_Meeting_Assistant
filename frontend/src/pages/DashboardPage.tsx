import { Link } from "react-router";
import { ArrowRight, CheckSquare, Mic, Upload, Users, UserPlus, Activity } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { useActionItems, useHealth, useRecentMeetings, useTeams, useUsers } from "@/lib/queries";
import { formatDuration } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { MeetingRow } from "@/pages/meetings/MeetingsPage";
import { ActionItemRow } from "@/components/meetings/ActionItemRow";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Avatar } from "@/components/ui/avatar";

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <Card>
      <CardContent className="p-5">
        <div className="text-sm text-fg-muted">{label}</div>
        <div className="mt-1 text-3xl font-semibold tracking-tight tabular-nums">{value}</div>
        {hint ? <div className="mt-1 text-xs text-fg-subtle">{hint}</div> : null}
      </CardContent>
    </Card>
  );
}

export function DashboardPage() {
  const user = useAuth((s) => s.user)!;
  const org = useAuth((s) => s.organization);
  const teams = useTeams();
  const users = useUsers();
  const health = useHealth();
  const recent = useRecentMeetings(6);
  const myItems = useActionItems({ mine: true, status: "open", limit: 5 });
  const hour = new Date().getHours();
  const greeting = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const myTeams = teams.data?.filter((t) => t.my_role) ?? [];
  const totalSeconds = (recent.data?.items ?? []).reduce((n, m) => n + (m.duration_s ?? 0), 0);
  const processing = (recent.data?.items ?? []).filter((m) => m.status === "processing" || m.status === "uploaded").length;

  return (
    <>
      <PageHeader
        title={`${greeting}, ${user.name.split(" ")[0]}`}
        description={`${org?.name ?? "Your organization"} on MeetMind.`}
        actions={
          <Button asChild>
            <Link to="/upload"><Upload /> Upload recording</Link>
          </Button>
        }
      />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Meetings" value={recent.data?.total ?? "–"} hint={processing ? `${processing} processing now` : "all you can access"} />
        <Stat label="Recorded time" value={totalSeconds ? formatDuration(totalSeconds) : "–"} hint="across the latest meetings" />
        <Stat label="Teams" value={teams.data?.length ?? "–"} hint={`${myTeams.length} you belong to`} />
        <Stat
          label="System"
          value={health.data?.status === "ok" ? "Healthy" : health.data ? "Degraded" : "–"}
          hint={health.data ? `API v${health.data.version} · DB ${health.data.database} · Redis ${health.data.redis}` : undefined}
        />
      </div>

      <Card className="mt-6">
        <CardHeader className="flex-row items-center justify-between">
          <div>
            <CardTitle className="flex items-center gap-2"><Mic className="size-4 text-fg-muted" /> Recent meetings</CardTitle>
            <CardDescription>Newest first, with live processing status.</CardDescription>
          </div>
          <Button asChild variant="ghost" size="sm">
            <Link to="/meetings">All meetings <ArrowRight /></Link>
          </Button>
        </CardHeader>
        <CardContent className="p-0">
          {recent.data?.items.length ? (
            <div className="divide-y divide-border border-t border-border">
              {recent.data.items.map((m) => <MeetingRow key={m.id} meeting={m} />)}
            </div>
          ) : (
            <div className="border-t border-border p-6 text-center text-sm text-fg-muted">
              No meetings yet. <Link to="/upload" className="text-primary hover:underline">Upload a recording</Link> to get the first transcript.
            </div>
          )}
        </CardContent>
      </Card>

      <Card className="mt-6">
        <CardHeader className="flex-row items-center justify-between">
          <div>
            <CardTitle className="flex items-center gap-2"><CheckSquare className="size-4 text-fg-muted" /> My open action items</CardTitle>
            <CardDescription>
              {myItems.data ? (myItems.data.total === 0 ? "Nothing assigned to you right now." : `${myItems.data.total} open, newest meetings first.`) : "Items assigned to you across your meetings."}
            </CardDescription>
          </div>
          <Button asChild variant="ghost" size="sm">
            <Link to="/action-items">All action items <ArrowRight /></Link>
          </Button>
        </CardHeader>
        <CardContent className="px-5 py-0">
          {myItems.data?.items.length ? (
            <ul className="divide-y divide-border border-t border-border">
              {myItems.data.items.map((item) => <ActionItemRow key={item.id} item={item} showMeeting />)}
            </ul>
          ) : (
            <div className="border-t border-border py-5 text-center text-sm text-fg-muted">
              {myItems.isLoading ? "Loading…" : "No open action items are assigned to you. Items are picked up from meeting notes, or assigned from a meeting's Action items tab."}
            </div>
          )}
        </CardContent>
      </Card>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Your teams</CardTitle>
            <CardDescription>Meetings are scoped to teams.</CardDescription>
          </CardHeader>
          <CardContent>
            {myTeams.length === 0 ? (
              <div className="rounded-md border border-dashed border-border-strong p-4 text-sm text-fg-muted">
                You are not in any team yet.{" "}
                {user.is_org_admin ? <Link to="/teams" className="text-primary hover:underline">Create one</Link> : "Ask an admin to add you."}
              </div>
            ) : (
              <ul className="divide-y divide-border">
                {myTeams.map((team) => (
                  <li key={team.id}>
                    <Link to={`/teams/${team.id}`} className="flex items-center gap-3 py-2.5 hover:text-primary">
                      <span className="flex size-8 items-center justify-center rounded-md bg-bg-subtle text-fg-muted"><Users className="size-4" /></span>
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium">{team.name}</div>
                        <div className="text-xs text-fg-subtle">{team.member_count} member{team.member_count === 1 ? "" : "s"}</div>
                      </div>
                      <Badge variant={team.my_role === "team_admin" ? "primary" : "default"}>{team.my_role === "team_admin" ? "Team admin" : "Member"}</Badge>
                      <ArrowRight className="size-4 text-fg-subtle" />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>People</CardTitle>
            <CardDescription>Everyone in {org?.name ?? "the organization"}.</CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="divide-y divide-border">
              {(users.data ?? []).slice(0, 6).map((u) => (
                <li key={u.id} className="flex items-center gap-3 py-2.5">
                  <Avatar name={u.name} />
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium">{u.name}</div>
                    <div className="truncate text-xs text-fg-subtle">{u.email}</div>
                  </div>
                  {u.is_org_admin ? <Badge variant="info">Org admin</Badge> : null}
                  {!u.is_active ? <Badge variant="danger">Disabled</Badge> : null}
                </li>
              ))}
            </ul>
            {user.is_org_admin ? (
              <Button asChild variant="outline" size="sm" className="mt-3">
                <Link to="/admin/users"><UserPlus /> Invite people</Link>
              </Button>
            ) : null}
          </CardContent>
        </Card>
      </div>

      {user.is_org_admin && (recent.data?.total ?? 0) === 0 ? (
        <Card className="mt-6">
          <CardHeader>
            <CardTitle className="flex items-center gap-2"><Activity className="size-4 text-fg-muted" /> Rollout checklist</CardTitle>
          </CardHeader>
          <CardContent>
            <ol className="list-decimal space-y-1.5 pl-5 text-sm text-fg-muted">
              <li>Create a team for each group that meets regularly (<Link to="/teams" className="text-primary hover:underline">Teams</Link>).</li>
              <li>Invite teammates and assign team admins (<Link to="/admin/users" className="text-primary hover:underline">People & invites</Link>).</li>
              <li>Upload a past recording to check transcription quality (<Link to="/upload" className="text-primary hover:underline">Upload</Link>).</li>
            </ol>
          </CardContent>
        </Card>
      ) : null}
    </>
  );
}
