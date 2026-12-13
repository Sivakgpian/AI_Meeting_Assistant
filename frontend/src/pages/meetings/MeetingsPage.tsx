import { useState } from "react";
import { Link } from "react-router";
import { Mic, Search, Upload } from "lucide-react";
import { useMeetings, useTeams, type MeetingFilters } from "@/lib/queries";
import { useProgressStore } from "@/lib/ws";
import type { Meeting } from "@/lib/types";
import { formatDate, formatDuration, relativeTime } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { MeetingStatusBadge, PLATFORM_LABEL } from "@/components/meetings/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";

export function MeetingRow({ meeting }: { meeting: Meeting }) {
  const live = useProgressStore((s) => s.events[meeting.id]);
  const progress = live?.overall_pct ?? meeting.latest_job?.progress;
  return (
    <Link to={`/meetings/${meeting.id}`} className="flex items-center gap-4 px-5 py-3.5 transition-colors hover:bg-bg-subtle">
      <span className="flex size-10 shrink-0 items-center justify-center rounded-md bg-primary-soft text-primary">
        <Mic className="size-4" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <h3 className="truncate font-medium">{meeting.title}</h3>
          <MeetingStatusBadge status={meeting.status} progress={meeting.status === "processing" ? progress : undefined} />
        </div>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-fg-muted">
          <span title={formatDate(meeting.starts_at)}>{relativeTime(meeting.starts_at)}</span>
          {meeting.duration_s ? <span>{formatDuration(meeting.duration_s)}</span> : null}
          <span>{PLATFORM_LABEL[meeting.platform]}</span>
          {meeting.team_name ? <Badge variant="outline">{meeting.team_name}</Badge> : <Badge variant="outline">Private</Badge>}
          {meeting.owner_name ? <span>by {meeting.owner_name}</span> : null}
        </div>
      </div>
    </Link>
  );
}

export function MeetingsPage() {
  const [filters, setFilters] = useState<MeetingFilters>({});
  const [cursor, setCursor] = useState<string | null>(null);
  const [pages, setPages] = useState<Meeting[]>([]);
  const teams = useTeams();
  const meetings = useMeetings(filters, cursor);

  const update = (patch: MeetingFilters) => {
    setFilters((f) => ({ ...f, ...patch }));
    setCursor(null);
    setPages([]);
  };

  // Date range (local calendar days, inclusive) sent as ISO instants.
  const [dates, setDates] = useState({ from: "", to: "" });
  const setDate = (which: "from" | "to", day: string) => {
    setDates((d) => ({ ...d, [which]: day }));
    if (!day) return update({ [which]: undefined });
    const [y, mo, d] = day.split("-").map(Number);
    const instant = which === "from" ? new Date(y, mo - 1, d, 0, 0, 0, 0) : new Date(y, mo - 1, d, 23, 59, 59, 999);
    update({ [which]: instant.toISOString() });
  };

  const items = cursor ? [...pages, ...(meetings.data?.items ?? [])] : (meetings.data?.items ?? []);
  const loadMore = () => {
    if (!meetings.data?.next_cursor) return;
    setPages(items);
    setCursor(meetings.data.next_cursor);
  };

  return (
    <>
      <PageHeader
        title="Meetings"
        description="Every recording you can access, newest first."
        actions={
          <Button asChild>
            <Link to="/upload">
              <Upload /> Upload recording
            </Link>
          </Button>
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-fg-subtle" />
          <Input placeholder="Search titles" className="w-64 pl-8" value={filters.q ?? ""} onChange={(e) => update({ q: e.target.value || undefined })} />
        </div>
        <Select value={filters.team_id ?? ""} onChange={(e) => update({ team_id: e.target.value || undefined })} className="w-48" aria-label="Team">
          <option value="">All teams</option>
          {(teams.data ?? []).map((t) => (
            <option key={t.id} value={t.id}>{t.name}</option>
          ))}
        </Select>
        <Select value={filters.status ?? ""} onChange={(e) => update({ status: e.target.value || undefined })} className="w-40" aria-label="Status">
          <option value="">Any status</option>
          <option value="ready">Ready</option>
          <option value="processing">Processing</option>
          <option value="failed">Failed</option>
        </Select>
        <Select value={filters.platform ?? ""} onChange={(e) => update({ platform: e.target.value || undefined })} className="w-44" aria-label="Platform">
          <option value="">Any platform</option>
          {Object.entries(PLATFORM_LABEL).map(([k, v]) => (
            <option key={k} value={k}>{v}</option>
          ))}
        </Select>
        <Input type="date" value={dates.from} max={dates.to || undefined} onChange={(e) => setDate("from", e.target.value)} className="w-38" aria-label="From date" title="From" />
        <Input type="date" value={dates.to} min={dates.from || undefined} onChange={(e) => setDate("to", e.target.value)} className="w-38" aria-label="To date" title="To" />
        <span className="ml-auto text-xs text-fg-subtle">{meetings.data ? `${meetings.data.total} meeting${meetings.data.total === 1 ? "" : "s"}` : ""}</span>
      </div>
      {filters.q?.trim() ? (
        <p className="-mt-2 mb-4 text-xs text-fg-muted">
          Filtering by title.{" "}
          <Link to={`/search?q=${encodeURIComponent(filters.q.trim())}`} className="font-medium text-primary hover:underline">
            Search transcripts and notes for “{filters.q.trim()}”
          </Link>
        </p>
      ) : null}

      {meetings.isLoading ? (
        <PageLoader />
      ) : items.length === 0 ? (
        <EmptyState
          icon={Mic}
          title="No meetings yet"
          description="Upload a recording to get a transcript, or wait for the meeting bot in a later phase."
          action={
            <Button asChild>
              <Link to="/upload"><Upload /> Upload recording</Link>
            </Button>
          }
        />
      ) : (
        <Card className="divide-y divide-border overflow-hidden p-0">
          {items.map((m) => (
            <MeetingRow key={m.id} meeting={m} />
          ))}
        </Card>
      )}
      {meetings.data?.next_cursor ? (
        <div className="mt-4 flex justify-center">
          <Button variant="outline" onClick={loadMore} loading={meetings.isFetching}>Load more</Button>
        </div>
      ) : null}
    </>
  );
}
