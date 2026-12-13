import { useEffect, useMemo } from "react";
import { useParams } from "react-router";
import { AudioLines, Clock, Link2Off } from "lucide-react";
import { ApiError } from "@/lib/api";
import { type SharedMeeting, useSharedMeeting } from "@/lib/enterprise";
import { usePlayer } from "@/lib/player";
import { speakerColor } from "@/lib/speakers";
import { cn, formatDate, formatDuration } from "@/lib/utils";
import { WaveformPlayer } from "@/components/meetings/WaveformPlayer";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, PageLoader } from "@/components/ui/empty";

const PLATFORM: Record<string, string> = {
  meet: "Google Meet",
  teams: "Microsoft Teams",
  zoom: "Zoom",
  in_person: "In person",
  upload: "Upload",
  other: "Other",
};

function Timestamp({ seconds, playable }: { seconds: number | null; playable: boolean }) {
  const seek = usePlayer((s) => s.seek);
  if (seconds == null) return null;
  if (!playable) return <span className="font-mono text-xs text-fg-subtle">{formatDuration(seconds)}</span>;
  return (
    <button type="button" onClick={() => seek(seconds)} className="font-mono text-xs text-primary hover:underline">
      {formatDuration(seconds)}
    </button>
  );
}

function Notes({ data, playable }: { data: SharedMeeting; playable: boolean }) {
  const notes = data.notes;
  if (!notes) {
    return <p className="text-sm text-fg-muted">No notes were generated for this meeting.</p>;
  }
  return (
    <div className="space-y-5 text-sm">
      {notes.overview ? <p className="leading-6">{notes.overview}</p> : null}
      {notes.key_points?.length ? (
        <section>
          <h3 className="mb-1.5 font-semibold">Key points</h3>
          <ul className="list-disc space-y-1 pl-5">
            {notes.key_points.map((p, i) => <li key={i}>{p}</li>)}
          </ul>
        </section>
      ) : null}
      {data.action_items.length ? (
        <section>
          <h3 className="mb-1.5 font-semibold">Action items</h3>
          <ul className="space-y-2">
            {data.action_items.map((a, i) => (
              <li key={i} className="flex gap-2">
                <input type="checkbox" readOnly checked={a.status === "done"} className="mt-1 size-4 accent-primary" aria-label="Done" />
                <div>
                  <div className={cn(a.status === "done" && "text-fg-muted line-through")}>{a.text}</div>
                  <div className="text-xs text-fg-muted">
                    {[a.owner, a.due ? `due ${a.due}` : null].filter(Boolean).join(" · ")}{" "}
                    <Timestamp seconds={a.start_s} playable={playable} />
                  </div>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {notes.decisions?.length ? (
        <section>
          <h3 className="mb-1.5 font-semibold">Decisions</h3>
          <ul className="list-disc space-y-1 pl-5">
            {notes.decisions.map((d, i) => (
              <li key={i}>
                {d.text} <Timestamp seconds={d.evidence?.start_s ?? null} playable={playable} />
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {notes.questions?.length ? (
        <section>
          <h3 className="mb-1.5 font-semibold">Questions</h3>
          <ul className="space-y-2">
            {notes.questions.map((q, i) => (
              <li key={i}>
                <div className="font-medium">{q.question}</div>
                {q.answer ? <div className="text-fg-muted">{q.answer}</div> : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      {notes.outline?.length ? (
        <section>
          <h3 className="mb-1.5 font-semibold">Outline</h3>
          <ul className="space-y-1">
            {notes.outline.map((o, i) => (
              <li key={i} className="flex gap-2">
                <Timestamp seconds={o.start_s} playable={playable} />
                <span>{o.title}</span>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

function SharedTranscript({ data, playable }: { data: SharedMeeting; playable: boolean }) {
  const currentTime = usePlayer((s) => s.currentTime);
  const playing = usePlayer((s) => s.playing);
  const seek = usePlayer((s) => s.seek);
  const colors = useMemo(() => new Map(data.speakers.map((s) => [s.name, s.color_index])), [data.speakers]);
  if (data.segments.length === 0) return <p className="text-sm text-fg-muted">No transcript is available.</p>;
  return (
    <ol className="space-y-3">
      {data.segments.map((seg, i) => {
        const active = playable && (playing || currentTime > 0) && currentTime >= seg.start_s && currentTime < seg.end_s;
        const color = seg.speaker ? colors.get(seg.speaker) : undefined;
        return (
          <li key={i} className={cn("rounded-md px-2 py-1.5", active && "bg-primary-soft")}>
            <div className="mb-0.5 flex items-center gap-2 text-xs">
              {seg.speaker ? (
                <span className="font-semibold" style={color !== undefined ? { color: speakerColor(color) } : undefined}>
                  {seg.speaker}
                </span>
              ) : null}
              <Timestamp seconds={seg.start_s} playable={playable} />
            </div>
            <p
              className={cn("text-sm leading-6", playable && "cursor-pointer")}
              onClick={playable ? () => seek(seg.start_s) : undefined}
            >
              {seg.text}
            </p>
          </li>
        );
      })}
    </ol>
  );
}

/** Public read-only meeting page reached through a share link (no sign-in). */
export function SharePage() {
  const { token = "" } = useParams();
  const shared = useSharedMeeting(token);
  const reset = usePlayer((s) => s.reset);
  useEffect(() => {
    reset();
    return () => reset();
  }, [reset]);
  useEffect(() => {
    if (shared.data) document.title = `${shared.data.title} · MeetMind`;
  }, [shared.data]);

  const data = shared.data;
  const playable = !!data?.audio;

  return (
    <div className="min-h-dvh bg-bg">
      <header className="border-b border-border bg-bg-elevated">
        <div className="mx-auto flex h-14 max-w-5xl items-center gap-2 px-4 md:px-8">
          <span className="flex size-8 items-center justify-center rounded-md bg-primary text-primary-fg">
            <AudioLines className="size-4" />
          </span>
          <span className="text-sm font-semibold">MeetMind</span>
          {data?.org_name ? <span className="text-sm text-fg-subtle">· shared by {data.org_name}</span> : null}
        </div>
      </header>
      <main className="mx-auto w-full max-w-5xl px-4 py-6 md:px-8 md:py-8">
        {shared.isLoading ? (
          <PageLoader />
        ) : !data ? (
          <EmptyState
            icon={Link2Off}
            title="This link does not work"
            description={shared.error instanceof ApiError && shared.error.status !== 404 ? shared.error.message : "It may have expired or been revoked. Ask the person who shared it for a new link."}
          />
        ) : (
          <>
            <div className="mb-6">
              <h1 className="text-2xl font-semibold tracking-tight">{data.title}</h1>
              <p className="mt-1 flex flex-wrap items-center gap-x-2 text-sm text-fg-muted">
                <span>{formatDate(data.starts_at)}</span>
                {data.duration_s ? <span>· {formatDuration(data.duration_s)}</span> : null}
                <span>· {PLATFORM[data.platform] ?? data.platform}</span>
                <Badge variant="outline" className="ml-1">
                  <Clock className="size-3" /> Link expires {formatDate(data.expires_at)}
                </Badge>
              </p>
            </div>
            {data.audio ? (
              <WaveformPlayer
                src={data.audio.url}
                peaks={data.peaks ?? undefined}
                className="sticky top-0 z-10 mb-6"
                onError={() => void shared.refetch()}
              />
            ) : null}
            <div className={cn("grid gap-6", data.include_notes && data.include_transcript && "lg:grid-cols-[1fr_1.2fr]")}>
              {data.include_notes ? (
                <Card className="self-start">
                  <CardHeader><CardTitle>Notes</CardTitle></CardHeader>
                  <CardContent><Notes data={data} playable={playable} /></CardContent>
                </Card>
              ) : null}
              {data.include_transcript ? (
                <Card>
                  <CardHeader><CardTitle>Transcript</CardTitle></CardHeader>
                  <CardContent><SharedTranscript data={data} playable={playable} /></CardContent>
                </Card>
              ) : null}
            </div>
            <p className="mt-8 text-center text-xs text-fg-subtle">
              Read-only copy. Views of this page are recorded by {data.org_name || "the organization"}.
            </p>
          </>
        )}
      </main>
    </div>
  );
}
