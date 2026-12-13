import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { ChevronLeft, ChevronRight, FileText, Search as SearchIcon, X } from "lucide-react";
import { ApiError } from "@/lib/api";
import { deepLinkValue } from "@/lib/deeplink";
import { useTeams } from "@/lib/queries";
import { clock, SEARCH_PAGE_SIZE, useSearch, type MeetingHit, type SearchParams } from "@/lib/search";
import { formatDate, formatDuration } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { PLATFORM_LABEL } from "@/components/meetings/StatusBadge";
import { Snippet } from "@/components/search/Snippet";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState, Spinner } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";

const FILTER_KEYS = ["team_id", "speaker", "platform", "from", "to"] as const;

function readParams(params: URLSearchParams): SearchParams {
  return {
    q: params.get("q") ?? "",
    team_id: params.get("team_id") ?? undefined,
    speaker: params.get("speaker") ?? undefined,
    platform: params.get("platform") ?? undefined,
    from: params.get("from") ?? undefined,
    to: params.get("to") ?? undefined,
    offset: Number(params.get("offset") ?? 0) || 0,
  };
}

function ResultCard({ hit }: { hit: MeetingHit }) {
  const more = hit.segment_matches - hit.segments.length;
  return (
    <Card>
      <CardContent className="p-4">
        <Link to={`/meetings/${hit.meeting_id}`} className="text-base font-semibold hover:text-primary">
          <Snippet parts={hit.title_snippet} />
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
          <span>{formatDate(hit.starts_at)}</span>
          {hit.duration_s ? <span>{formatDuration(hit.duration_s)}</span> : null}
          <span>{PLATFORM_LABEL[hit.platform] ?? hit.platform}</span>
          <Badge variant="outline">{hit.team_name ?? "Private"}</Badge>
          {hit.segment_matches ? (
            <span>
              {hit.segment_matches} matching line{hit.segment_matches === 1 ? "" : "s"}
            </span>
          ) : null}
          {hit.notes_match ? <Badge variant="primary">Notes match</Badge> : null}
        </div>
        {hit.notes_match && hit.notes_snippet?.length ? (
          <div className="mt-3 flex gap-2 rounded-md bg-bg-subtle px-3 py-2 text-sm">
            <FileText className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
            <p className="min-w-0">
              <span className="mr-1 text-xs font-medium uppercase tracking-wide text-fg-subtle">Notes</span>
              <Snippet parts={hit.notes_snippet} />
            </p>
          </div>
        ) : null}
        {hit.segments.length ? (
          <ul className="mt-3 space-y-1">
            {hit.segments.map((s) => (
              <li key={s.segment_id}>
                <Link
                  to={`/meetings/${hit.meeting_id}?t=${deepLinkValue(s.start_s)}`}
                  className="group grid grid-cols-[3.5rem_1fr] gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-bg-subtle"
                  title="Open the meeting at this moment"
                >
                  <span className="pt-px font-mono text-xs text-primary group-hover:underline">{clock(s.start_s)}</span>
                  <span className="min-w-0">
                    {s.speaker_name ? <span className="mr-1 font-medium">{s.speaker_name}:</span> : null}
                    <Snippet parts={s.snippet} className="text-fg-muted" />
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : null}
        {more > 0 ? (
          <Link to={`/meetings/${hit.meeting_id}`} className="mt-1 inline-block px-2 text-xs text-fg-subtle hover:text-fg">
            + {more} more match{more === 1 ? "" : "es"} in this meeting
          </Link>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function SearchPage() {
  const [params, setParams] = useSearchParams();
  const current = readParams(params);
  const [draft, setDraft] = useState(current.q);
  const [speakerDraft, setSpeakerDraft] = useState(current.speaker ?? "");
  const teams = useTeams();
  const search = useSearch(current);

  // Keep the inputs in sync when the URL changes from elsewhere (header search box, back button).
  useEffect(() => setDraft(current.q), [current.q]);
  useEffect(() => setSpeakerDraft(current.speaker ?? ""), [current.speaker]);

  const update = (patch: Partial<Record<keyof SearchParams, string | undefined>>, resetOffset = true) => {
    setParams((p) => {
      for (const [k, v] of Object.entries(patch)) {
        if (v === undefined || v === "") p.delete(k);
        else p.set(k, v);
      }
      if (resetOffset) p.delete("offset");
      return p;
    });
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    update({ q: draft.trim() || undefined, speaker: speakerDraft.trim() || undefined });
  };

  const hasFilters = FILTER_KEYS.some((k) => params.get(k));
  const data = search.data;
  const offset = current.offset ?? 0;
  const error = search.error instanceof ApiError ? search.error.message : search.error ? "Search failed" : null;

  return (
    <>
      <PageHeader title="Search" description="Find what was said or decided across every meeting you can access." />
      <form onSubmit={submit} className="mb-3 flex gap-2">
        <div className="relative flex-1">
          <SearchIcon className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-fg-subtle" />
          <Input
            autoFocus
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder='Search transcripts and notes, e.g. budget "launch date" -draft'
            className="h-10 pl-9 text-base"
            aria-label="Search query"
            maxLength={300}
          />
        </div>
        <Button type="submit" className="h-10">Search</Button>
      </form>
      <div className="mb-5 flex flex-wrap items-center gap-2">
        <Select value={current.team_id ?? ""} onChange={(e) => update({ team_id: e.target.value || undefined })} className="w-44" aria-label="Team">
          <option value="">All teams</option>
          {(teams.data ?? []).map((t) => (
            <option key={t.id} value={t.id}>{t.name}</option>
          ))}
        </Select>
        <Input
          value={speakerDraft}
          onChange={(e) => setSpeakerDraft(e.target.value)}
          onBlur={() => speakerDraft.trim() !== (current.speaker ?? "") && update({ speaker: speakerDraft.trim() || undefined })}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              update({ speaker: speakerDraft.trim() || undefined });
            }
          }}
          placeholder="Speaker name"
          className="w-44"
          aria-label="Speaker name"
        />
        <Select value={current.platform ?? ""} onChange={(e) => update({ platform: e.target.value || undefined })} className="w-40" aria-label="Platform">
          <option value="">Any platform</option>
          {Object.entries(PLATFORM_LABEL).map(([k, v]) => (
            <option key={k} value={k}>{v}</option>
          ))}
        </Select>
        <label className="flex items-center gap-1.5 text-xs text-fg-muted">
          From
          <Input type="date" value={current.from ?? ""} max={current.to} onChange={(e) => update({ from: e.target.value || undefined })} className="w-38" aria-label="From date" />
        </label>
        <label className="flex items-center gap-1.5 text-xs text-fg-muted">
          To
          <Input type="date" value={current.to ?? ""} min={current.from} onChange={(e) => update({ to: e.target.value || undefined })} className="w-38" aria-label="To date" />
        </label>
        {hasFilters ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              setSpeakerDraft("");
              update(Object.fromEntries(FILTER_KEYS.map((k) => [k, undefined])));
            }}
          >
            <X /> Clear filters
          </Button>
        ) : null}
      </div>

      {!current.q.trim() ? (
        <EmptyState
          icon={SearchIcon}
          title="Search your meetings"
          description='Matches words in transcripts, titles and meeting notes. Use quotes for an exact phrase ("next sprint"), "or" for alternatives, and a minus sign to exclude a word.'
        />
      ) : error ? (
        <EmptyState title="Search failed" description={error} />
      ) : search.isLoading ? (
        <div className="flex h-40 items-center justify-center"><Spinner className="size-6" /></div>
      ) : data && data.items.length === 0 ? (
        <EmptyState
          icon={SearchIcon}
          title="No matches"
          description={hasFilters ? "Nothing matched with these filters. Try clearing some of them." : "Try other words, or fewer of them."}
        />
      ) : data ? (
        <>
          <div className="mb-3 flex items-center justify-between text-xs text-fg-subtle">
            <span>
              {data.total_meetings} meeting{data.total_meetings === 1 ? "" : "s"} · {data.total_segments} matching line
              {data.total_segments === 1 ? "" : "s"}
            </span>
            <span className="flex items-center gap-2">
              {search.isFetching ? <Spinner className="size-3.5" /> : null}
              {Math.round(data.took_ms)} ms
            </span>
          </div>
          <div className="space-y-3">
            {data.items.map((hit) => (
              <ResultCard key={hit.meeting_id} hit={hit} />
            ))}
          </div>
          {data.total_meetings > SEARCH_PAGE_SIZE ? (
            <div className="mt-5 flex items-center justify-center gap-3">
              <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => update({ offset: String(Math.max(0, offset - SEARCH_PAGE_SIZE)) }, false)}>
                <ChevronLeft /> Previous
              </Button>
              <span className="text-xs text-fg-muted">
                {offset + 1}–{Math.min(offset + SEARCH_PAGE_SIZE, data.total_meetings)} of {data.total_meetings}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={offset + SEARCH_PAGE_SIZE >= data.total_meetings}
                onClick={() => update({ offset: String(offset + SEARCH_PAGE_SIZE) }, false)}
              >
                Next <ChevronRight />
              </Button>
            </div>
          ) : null}
        </>
      ) : null}
    </>
  );
}
