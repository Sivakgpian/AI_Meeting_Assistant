import { useEffect, useRef, useState } from "react";
import { Loader2, MessageCircleQuestion, Send, Square } from "lucide-react";
import { ApiError } from "@/lib/api";
import { askMeeting } from "@/lib/ask";
import type { AskCitation } from "@/lib/types";
import { cn } from "@/lib/utils";
import { TimeChip } from "@/components/meetings/EvidenceChip";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/input";

interface Entry {
  id: number;
  question: string;
  answer: string;
  citations: AskCitation[];
  error: string | null;
  streaming: boolean;
  cancelled: boolean;
}

const INLINE_CITATION = /\[((?:\d{1,2}:)?\d{1,3}:\d{2})\]/g;

/** "mm:ss" or "h:mm:ss" to seconds; null when malformed. */
export function parseMmss(label: string): number | null {
  const parts = label.split(":").map((p) => Number(p));
  if (parts.some((n) => Number.isNaN(n))) return null;
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return null;
}

/** Answer text with its [mm:ss] citations rendered as seek chips. */
function AnswerText({ text, onSeek }: { text: string; onSeek: (t: number) => void }) {
  const nodes: React.ReactNode[] = [];
  let last = 0;
  let key = 0;
  for (const match of text.matchAll(INLINE_CITATION)) {
    const index = match.index ?? 0;
    if (index > last) nodes.push(text.slice(last, index));
    const seconds = parseMmss(match[1]);
    if (seconds === null) nodes.push(match[0]);
    else nodes.push(<TimeChip key={key++} seconds={seconds} label={match[1]} onSeek={onSeek} className="mx-0.5 align-baseline" />);
    last = index + match[0].length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return <>{nodes}</>;
}

let nextId = 1;

/**
 * Ask a question about the meeting; the answer streams in. The history lives in this component
 * for the page session (the tab keeps it mounted).
 */
export function AskPanel({
  meetingId,
  hasTranscript,
  onSeek,
  className,
}: {
  meetingId: string;
  hasTranscript: boolean;
  onSeek: (t: number) => void;
  className?: string;
}) {
  const [history, setHistory] = useState<Entry[]>([]);
  const [question, setQuestion] = useState("");
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const controller = useRef<AbortController | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const streaming = history.some((h) => h.streaming);

  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    if (history.length) endRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [history.length]);

  const patch = (id: number, fn: (e: Entry) => Entry) => setHistory((h) => h.map((e) => (e.id === id ? fn(e) : e)));

  const submit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const q = question.trim();
    if (q.length < 3 || streaming) return;
    const id = nextId++;
    setHistory((h) => [...h, { id, question: q, answer: "", citations: [], error: null, streaming: true, cancelled: false }]);
    setQuestion("");
    setUnavailable(null);
    const ac = new AbortController();
    controller.current = ac;
    try {
      await askMeeting(meetingId, q, {
        signal: ac.signal,
        onToken: (text) => patch(id, (en) => ({ ...en, answer: en.answer + text })),
        onDone: (citations) => patch(id, (en) => ({ ...en, citations, streaming: false })),
        onError: (message) => patch(id, (en) => ({ ...en, error: message, streaming: false })),
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        setUnavailable(err.message);
        setHistory((h) => h.filter((en) => en.id !== id));
        setQuestion(q);
      } else {
        patch(id, (en) => ({ ...en, error: err instanceof ApiError ? err.message : "Could not reach the server", streaming: false }));
      }
    } finally {
      if (controller.current === ac) controller.current = null;
      patch(id, (en) => (en.streaming ? { ...en, streaming: false, cancelled: ac.signal.aborted } : en));
    }
  };

  const cancel = () => {
    controller.current?.abort();
    setHistory((h) => h.map((en) => (en.streaming ? { ...en, streaming: false, cancelled: true } : en)));
  };

  return (
    <div className={cn("flex flex-col gap-3", className)}>
      {history.length === 0 ? (
        <div className="rounded-md border border-dashed border-border-strong p-4 text-sm text-fg-muted">
          <MessageCircleQuestion className="mb-2 size-5 text-fg-subtle" />
          Ask anything about this meeting: “What did we decide about the launch date?”, “What is Sam responsible for?”. Answers cite the moment in the recording.
        </div>
      ) : (
        <ol className="space-y-4" aria-live="polite">
          {history.map((en) => (
            <li key={en.id} className="space-y-2">
              <div className="rounded-md bg-primary-soft/60 px-3 py-2 text-sm font-medium">{en.question}</div>
              <div className="px-1 text-sm leading-6">
                {en.answer ? (
                  <p className="whitespace-pre-wrap">
                    <AnswerText text={en.answer} onSeek={onSeek} />
                    {en.streaming ? <span className="ml-1 inline-block size-2 animate-pulse rounded-full bg-primary align-middle" aria-hidden /> : null}
                  </p>
                ) : en.streaming ? (
                  <p className="flex items-center gap-2 text-fg-muted"><Loader2 className="size-4 animate-spin" /> Thinking…</p>
                ) : null}
                {en.error ? <p className="mt-1 text-xs text-danger">{en.error}</p> : null}
                {en.cancelled ? <p className="mt-1 text-xs text-fg-subtle">Stopped.</p> : null}
                {en.citations.length > 0 ? (
                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                    <span className="text-xs text-fg-subtle">Cited:</span>
                    {en.citations.map((c) => (
                      <TimeChip key={c.start_s} seconds={c.start_s} label={c.label || undefined} onSeek={onSeek} />
                    ))}
                  </div>
                ) : null}
              </div>
            </li>
          ))}
          <div ref={endRef} />
        </ol>
      )}

      {unavailable ? (
        <div className="rounded-md border border-warning/40 bg-warning-soft px-3 py-2 text-sm text-fg" role="alert">
          {unavailable}
        </div>
      ) : null}
      {!hasTranscript ? <p className="text-xs text-fg-subtle">Questions can be asked once the transcript is ready.</p> : null}

      <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-2">
        <Textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void submit();
            }
          }}
          placeholder="Ask about this meeting…"
          rows={2}
          maxLength={1000}
          disabled={!hasTranscript}
          aria-label="Your question"
          className="min-h-16"
        />
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-fg-subtle">Enter sends, Shift+Enter adds a line.</span>
          {streaming ? (
            <Button type="button" variant="outline" size="sm" onClick={cancel}><Square /> Stop</Button>
          ) : (
            <Button type="submit" size="sm" disabled={!hasTranscript || question.trim().length < 3}><Send /> Ask</Button>
          )}
        </div>
      </form>
    </div>
  );
}
