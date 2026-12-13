import { useMemo, useState } from "react";
import { CheckSquare, FileText, Gavel, Layers, Loader2, MessageCircleQuestion, NotebookPen, RefreshCw, Sparkles, Users } from "lucide-react";
import { useMeetingActionItems } from "@/lib/queries";
import type { Intelligence, Job, MeetingType, ProgressEvent, Speaker, StageStatus, User } from "@/lib/types";
import { cn, formatDate } from "@/lib/utils";
import { ActionItemRow } from "@/components/meetings/ActionItemRow";
import { AskPanel } from "@/components/meetings/AskPanel";
import { EvidenceChip, TimeChip } from "@/components/meetings/EvidenceChip";
import type { SpeakerActions } from "@/components/meetings/SpeakerChip";
import { SpeakersPanel } from "@/components/meetings/SpeakersPanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Spinner } from "@/components/ui/empty";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

export const MEETING_TYPE_LABEL: Record<MeetingType, string> = {
  standup: "Stand-up",
  planning: "Planning",
  review: "Review",
  decision: "Decision meeting",
  one_on_one: "One-on-one",
  interview: "Interview",
  training: "Training",
  customer: "Customer meeting",
  other: "Meeting",
};

export interface SpeakersTabProps {
  visible: Speaker[];
  all: Speaker[];
  users: User[];
  editable: boolean;
  actions: SpeakerActions;
  filter: string | null;
  onToggleFilter: (id: string) => void;
}

interface Props {
  meetingId: string;
  meetingTitle: string;
  /** `undefined` while loading, `null` when the meeting has no notes yet. */
  intel: Intelligence | null | undefined;
  intelLoading: boolean;
  job: Job | null | undefined;
  live: ProgressEvent | null | undefined;
  isProcessing: boolean;
  canEdit: boolean;
  users: User[];
  hasTranscript: boolean;
  speakers: SpeakersTabProps | null;
  onSeek: (t: number) => void;
  onUseTitle: (title: string) => Promise<void>;
  onRegenerate: () => Promise<void>;
  regenerating: boolean;
  className?: string;
}

/** The "intelligence" stage of the latest job with live overrides, as StageTimeline derives them. */
function intelligenceStage(job: Job | null | undefined, live: ProgressEvent | null | undefined) {
  const row = job?.stages.find((s) => s.stage === "intelligence");
  if (!row) return null;
  let status: StageStatus = live?.extra?.stages?.find((l) => l.stage === "intelligence")?.status ?? row.status;
  if (live && live.stage === "intelligence" && live.type === "progress") status = "running";
  const message = live && live.stage === "intelligence" ? live.message : null;
  const reason = typeof row.metrics.reason === "string" ? row.metrics.reason : null;
  return { status, message, reason, error: row.error };
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return <h4 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-fg-subtle">{children}</h4>;
}

function RegenerateButton({ canEdit, onRegenerate, regenerating, isProcessing, size = "sm", label = "Regenerate" }: {
  canEdit: boolean;
  onRegenerate: () => Promise<void>;
  regenerating: boolean;
  isProcessing: boolean;
  size?: "sm" | "md";
  label?: string;
}) {
  if (!canEdit) return null;
  return (
    <Button variant="outline" size={size} onClick={() => void onRegenerate()} loading={regenerating} disabled={isProcessing} title={isProcessing ? "Wait for the current processing to finish" : undefined}>
      <RefreshCw /> {label}
    </Button>
  );
}

/** What the notes-dependent tabs show while there are no (usable) notes. */
function NotesUnavailable({ intel, job, live, isProcessing, canEdit, onRegenerate, regenerating }: Pick<Props, "intel" | "job" | "live" | "isProcessing" | "canEdit" | "onRegenerate" | "regenerating">) {
  const stage = intelligenceStage(job, live);
  const jobActive = job?.status === "running" || job?.status === "queued";
  const regen = <RegenerateButton canEdit={canEdit} onRegenerate={onRegenerate} regenerating={regenerating} isProcessing={isProcessing} label={intel ? "Try again" : "Write notes now"} />;

  if (intel && intel.status === "failed") {
    return (
      <div className="rounded-md border border-danger/40 bg-danger-soft/40 p-4 text-sm">
        <div className="font-medium text-danger">Meeting notes failed</div>
        {intel.error ? <p className="mt-1 font-mono text-xs text-fg-muted">{intel.error}</p> : null}
        <div className="mt-3">{regen}</div>
      </div>
    );
  }
  if (stage && (stage.status === "pending" || stage.status === "running") && jobActive) {
    return (
      <div className="flex flex-col items-center gap-2 rounded-md border border-dashed border-border-strong px-4 py-8 text-center">
        <Loader2 className="size-5 animate-spin text-primary" />
        <div className="text-sm font-medium">Writing meeting notes…</div>
        <p className="text-xs text-fg-muted">{stage.message ?? (stage.status === "running" ? "The model is reading the transcript." : "Waiting for the earlier stages to finish.")}</p>
      </div>
    );
  }
  if (stage && stage.status === "skipped") {
    return (
      <div className="rounded-md border border-warning/40 bg-warning-soft/50 p-4 text-sm">
        <div className="font-medium">Meeting notes unavailable{stage.reason ? `: ${stage.reason}` : ""}</div>
        <p className="mt-1 text-xs text-fg-muted">Configure the language model and generate the notes again.</p>
        <div className="mt-3">{regen}</div>
      </div>
    );
  }
  if (stage && stage.status === "failed") {
    return (
      <div className="rounded-md border border-danger/40 bg-danger-soft/40 p-4 text-sm">
        <div className="font-medium text-danger">Writing the notes failed</div>
        {stage.error ? <p className="mt-1 font-mono text-xs text-fg-muted">{stage.error.split("\n")[0]}</p> : null}
        <div className="mt-3">{regen}</div>
      </div>
    );
  }
  return (
    <div className="flex flex-col items-center gap-2 rounded-md border border-dashed border-border-strong px-4 py-8 text-center">
      <span className="flex size-10 items-center justify-center rounded-full bg-bg-subtle text-fg-muted"><Sparkles className="size-5" /></span>
      <div className="text-sm font-medium">No meeting notes yet</div>
      <p className="max-w-xs text-xs text-fg-muted">
        {isProcessing ? "Notes are written at the end of processing." : canEdit ? "Generate a summary, action items, decisions and topics from the transcript." : "Someone who can edit this meeting can generate them."}
      </p>
      {regen ? <div className="mt-2">{regen}</div> : null}
    </div>
  );
}

function NotesTab({ intel, meetingTitle, canEdit, isProcessing, onSeek, onUseTitle, onRegenerate, regenerating }: {
  intel: Intelligence;
  meetingTitle: string;
  canEdit: boolean;
  isProcessing: boolean;
  onSeek: (t: number) => void;
  onUseTitle: (title: string) => Promise<void>;
  onRegenerate: () => Promise<void>;
  regenerating: boolean;
}) {
  const p = intel.payload;
  const [titleBusy, setTitleBusy] = useState(false);
  const suggested = p.suggested_title?.trim();
  const showSuggestion = !!suggested && suggested !== meetingTitle.trim();
  const useTitle = async () => {
    if (!suggested) return;
    setTitleBusy(true);
    try {
      await onUseTitle(suggested);
    } finally {
      setTitleBusy(false);
    }
  };
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="primary"><NotebookPen className="size-3" /> {MEETING_TYPE_LABEL[p.meeting_type] ?? p.meeting_type}</Badge>
        <div className="ml-auto">
          <RegenerateButton canEdit={canEdit} onRegenerate={onRegenerate} regenerating={regenerating} isProcessing={isProcessing} />
        </div>
      </div>

      {showSuggestion ? (
        <div className="rounded-md border border-border bg-bg-subtle/60 p-3">
          <SectionTitle>Suggested title</SectionTitle>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-sm font-medium">{suggested}</div>
            {canEdit ? (
              <Button size="sm" variant="secondary" onClick={() => void useTitle()} loading={titleBusy}>Use as title</Button>
            ) : null}
          </div>
        </div>
      ) : null}

      {p.overview ? (
        <section>
          <SectionTitle>Overview</SectionTitle>
          <p className="text-sm leading-6">{p.overview}</p>
        </section>
      ) : null}

      {p.key_points.length > 0 ? (
        <section>
          <SectionTitle>Key points</SectionTitle>
          <ul className="list-disc space-y-1 pl-5 text-sm leading-6">
            {p.key_points.map((k, i) => <li key={i}>{k}</li>)}
          </ul>
        </section>
      ) : null}

      {p.outline.length > 0 ? (
        <section>
          <SectionTitle>Outline</SectionTitle>
          <ol className="space-y-1">
            {p.outline.map((o, i) => (
              <li key={i}>
                {o.start_s !== null ? (
                  <button
                    type="button"
                    className="flex w-full items-start gap-2 rounded-md px-1.5 py-1 text-left text-sm hover:bg-bg-subtle focus-visible:ring-2 focus-visible:ring-ring/40"
                    onClick={() => onSeek(o.start_s as number)}
                    title="Jump to this part"
                  >
                    <TimeChip seconds={o.start_s} className="pointer-events-none mt-0.5" />
                    <span className="leading-6">{o.title}</span>
                  </button>
                ) : (
                  <div className="flex items-start gap-2 px-1.5 py-1 text-sm"><span className="leading-6">{o.title}</span></div>
                )}
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      {p.keywords.length > 0 ? (
        <section>
          <SectionTitle>Keywords</SectionTitle>
          <div className="flex flex-wrap gap-1.5">
            {p.keywords.map((k) => <Badge key={k} variant="outline">{k}</Badge>)}
          </div>
        </section>
      ) : null}

      <footer className="border-t border-border pt-3 text-xs text-fg-subtle">
        <div>
          Written by {intel.provider}{intel.model ? ` · ${intel.model}` : ""} · {formatDate(intel.created_at)}
          {intel.llm_calls ? ` · ${intel.llm_calls} call${intel.llm_calls === 1 ? "" : "s"}` : ""}
        </div>
        {intel.unverified_count > 0 ? (
          <div className="mt-1 text-warning">
            {intel.unverified_count} quote{intel.unverified_count === 1 ? "" : "s"} could not be verified against the transcript.
          </div>
        ) : null}
      </footer>
    </div>
  );
}

function ActionItemsTab({ meetingId, intel, users, onSeek }: { meetingId: string; intel: Intelligence; users: User[]; onSeek: (t: number) => void }) {
  const list = useMeetingActionItems(meetingId);
  const items = list.data ?? intel.action_items;
  const open = items.filter((i) => i.status === "open");
  const rest = items.filter((i) => i.status !== "open");
  if (items.length === 0) return <p className="py-6 text-center text-sm text-fg-muted">No action items were found in this meeting.</p>;
  return (
    <div>
      <ul className="divide-y divide-border">
        {open.map((item) => <ActionItemRow key={item.id} item={item} users={users} onSeek={onSeek} />)}
      </ul>
      {rest.length > 0 ? (
        <details className="mt-2" open={open.length === 0}>
          <summary className="cursor-pointer select-none py-1 text-xs font-medium text-fg-muted hover:text-fg">
            {rest.length} done or dismissed
          </summary>
          <ul className="divide-y divide-border">
            {rest.map((item) => <ActionItemRow key={item.id} item={item} users={users} onSeek={onSeek} />)}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

function DecisionsTab({ intel, onSeek }: { intel: Intelligence; onSeek: (t: number) => void }) {
  const { decisions, questions } = intel.payload;
  if (decisions.length === 0 && questions.length === 0) {
    return <p className="py-6 text-center text-sm text-fg-muted">No decisions or questions were found in this meeting.</p>;
  }
  return (
    <div className="space-y-5">
      <section>
        <SectionTitle>Decisions · {decisions.length}</SectionTitle>
        {decisions.length === 0 ? <p className="text-sm text-fg-muted">None recorded.</p> : (
          <ul className="divide-y divide-border">
            {decisions.map((d, i) => (
              <li key={i} className="flex items-start gap-3 py-2.5">
                <Gavel className="mt-1 size-4 shrink-0 text-fg-subtle" />
                <div className="min-w-0 flex-1">
                  <div className="text-sm leading-6">{d.text}</div>
                  <div className="mt-1"><EvidenceChip quote={d.evidence.quote} startS={d.evidence.start_s} verified={d.evidence.verified} onSeek={onSeek} /></div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section>
        <SectionTitle>Questions · {questions.length}</SectionTitle>
        {questions.length === 0 ? <p className="text-sm text-fg-muted">None recorded.</p> : (
          <ul className="divide-y divide-border">
            {questions.map((q, i) => (
              <li key={i} className="py-2.5">
                <div className="text-sm font-medium leading-6">
                  {q.question}
                  {q.asked_by ? <span className="ml-1 text-xs font-normal text-fg-subtle">— {q.asked_by}</span> : null}
                </div>
                <div className={cn("mt-0.5 text-sm leading-6", q.answer ? "text-fg" : "text-fg-subtle italic")}>{q.answer ?? "Not answered in the meeting"}</div>
                <div className="mt-1"><EvidenceChip quote={q.evidence.quote} startS={q.evidence.start_s} verified={q.evidence.verified} onSeek={onSeek} /></div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function TopicsTab({ intel, onSeek }: { intel: Intelligence; onSeek: (t: number) => void }) {
  const { topics } = intel.payload;
  if (topics.length === 0) return <p className="py-6 text-center text-sm text-fg-muted">No topics were found in this meeting.</p>;
  return (
    <ol className="divide-y divide-border">
      {topics.map((t, i) => (
        <li key={i} className="py-2.5">
          <div className="flex items-start gap-2">
            {t.start_s !== null ? <TimeChip seconds={t.start_s} onSeek={onSeek} className="mt-0.5" /> : null}
            <div className="text-sm font-medium leading-6">{t.title}</div>
          </div>
          {t.summary ? <p className="mt-0.5 text-sm leading-6 text-fg-muted">{t.summary}</p> : null}
        </li>
      ))}
    </ol>
  );
}

function CountBadge({ n }: { n: number | undefined }) {
  if (!n) return null;
  return <span className="rounded-full bg-bg-subtle px-1.5 text-[11px] tabular-nums text-fg-muted">{n}</span>;
}

/**
 * Right-hand panel of the meeting page: notes, action items, decisions & questions, topics,
 * speakers and "Ask". Notes-dependent tabs explain the state while there are no notes.
 */
export function IntelligencePanel(props: Props) {
  const { meetingId, intel, intelLoading, users, hasTranscript, speakers, onSeek, className } = props;
  const [tab, setTab] = useState("notes");
  const usable = intel && intel.status === "ok" ? intel : null;

  const speakerSummaries = useMemo(() => {
    const out: Record<string, string> = {};
    if (!usable || !speakers) return out;
    const byName = new Map(usable.payload.speaker_summaries.map((s) => [s.speaker.trim().toLowerCase(), s.summary]));
    for (const s of speakers.visible) {
      const byId = usable.payload.speaker_summaries.find((x) => x.speaker_id && x.speaker_id === s.id);
      const summary = byId?.summary ?? byName.get(s.display_name.trim().toLowerCase()) ?? (s.user_name ? byName.get(s.user_name.trim().toLowerCase()) : undefined);
      if (summary) out[s.id] = summary;
    }
    return out;
  }, [usable, speakers]);

  const unavailable = <NotesUnavailable intel={intel} job={props.job} live={props.live} isProcessing={props.isProcessing} canEdit={props.canEdit} onRegenerate={props.onRegenerate} regenerating={props.regenerating} />;
  const loading = (
    <div className="flex h-40 items-center justify-center"><Spinner /></div>
  );
  const notesOr = (content: (i: Intelligence) => React.ReactNode) => (intelLoading && intel === undefined ? loading : usable ? content(usable) : unavailable);
  const p = usable?.payload;

  return (
    <Card className={cn("flex flex-col", className)}>
      <Tabs value={tab} onValueChange={setTab} className="flex min-h-0 flex-1 flex-col">
        <TabsList className="px-2" aria-label="Meeting intelligence">
          <TabsTrigger value="notes"><FileText /> Notes</TabsTrigger>
          <TabsTrigger value="actions"><CheckSquare /> Action items <CountBadge n={usable?.action_items.length} /></TabsTrigger>
          <TabsTrigger value="decisions"><Gavel /> Decisions & Q&A <CountBadge n={p ? p.decisions.length + p.questions.length : undefined} /></TabsTrigger>
          <TabsTrigger value="topics"><Layers /> Topics <CountBadge n={p?.topics.length} /></TabsTrigger>
          <TabsTrigger value="speakers"><Users /> Speakers <CountBadge n={speakers?.visible.length} /></TabsTrigger>
          <TabsTrigger value="ask"><MessageCircleQuestion /> Ask</TabsTrigger>
        </TabsList>
        <CardContent className="p-4">
          <TabsContent value="notes">
            {notesOr((i) => (
              <NotesTab intel={i} meetingTitle={props.meetingTitle} canEdit={props.canEdit} isProcessing={props.isProcessing} onSeek={onSeek} onUseTitle={props.onUseTitle} onRegenerate={props.onRegenerate} regenerating={props.regenerating} />
            ))}
          </TabsContent>
          <TabsContent value="actions">{notesOr((i) => <ActionItemsTab meetingId={meetingId} intel={i} users={users} onSeek={onSeek} />)}</TabsContent>
          <TabsContent value="decisions">{notesOr((i) => <DecisionsTab intel={i} onSeek={onSeek} />)}</TabsContent>
          <TabsContent value="topics">{notesOr((i) => <TopicsTab intel={i} onSeek={onSeek} />)}</TabsContent>
          <TabsContent value="speakers">
            {speakers && speakers.visible.length > 0 ? (
              <SpeakersPanel
                compact
                speakers={speakers.visible}
                allSpeakers={speakers.all}
                users={speakers.users}
                editable={speakers.editable}
                actions={speakers.actions}
                filter={speakers.filter}
                onToggleFilter={speakers.onToggleFilter}
                summaries={speakerSummaries}
              />
            ) : (
              <p className="py-6 text-center text-sm text-fg-muted">{hasTranscript ? "No speakers were identified." : "Speakers appear once the transcript is ready."}</p>
            )}
          </TabsContent>
          {/* Kept mounted so a streaming answer and the Q&A history survive switching tabs. */}
          <TabsContent value="ask" forceMount>
            <AskPanel meetingId={meetingId} hasTranscript={hasTranscript} onSeek={onSeek} />
          </TabsContent>
        </CardContent>
      </Tabs>
    </Card>
  );
}
