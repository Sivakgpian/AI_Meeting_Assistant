import { Check, Circle, Loader2, SkipForward, X } from "lucide-react";
import type { Job, ProgressEvent, StageStatus } from "@/lib/types";
import { cn } from "@/lib/utils";

const STAGE_LABEL: Record<string, string> = {
  preprocess: "Prepare audio",
  vad: "Detect speech",
  asr: "Transcribe",
  diarize: "Separate speakers",
  align: "Align speakers",
  identify_speakers: "Identify speakers",
  correct: "Apply glossary",
  intelligence: "Write meeting notes",
  index: "Index",
};

function Icon({ status }: { status: StageStatus }) {
  switch (status) {
    case "done":
      return <Check className="size-3.5" />;
    case "running":
      return <Loader2 className="size-3.5 animate-spin" />;
    case "failed":
      return <X className="size-3.5" />;
    case "skipped":
      return <SkipForward className="size-3.5" />;
    default:
      return <Circle className="size-3" />;
  }
}

export function StageTimeline({
  job,
  live,
  className,
}: {
  job: Job | null | undefined;
  live?: ProgressEvent | null;
  className?: string;
}) {
  if (!job) return null;
  const liveStages = live?.extra?.stages;
  const stages = job.stages.map((s) => {
    const override = liveStages?.find((l) => l.stage === s.stage);
    let status = override?.status ?? s.status;
    if (live && live.stage === s.stage && live.type === "progress") status = "running";
    return { ...s, status };
  });
  const overall = live?.overall_pct ?? job.progress;
  const message = live?.message ?? (job.status === "failed" ? job.error?.split("\n")[0] : job.current_stage ? STAGE_LABEL[job.current_stage] : null);

  return (
    <div className={cn("rounded-lg border border-border bg-bg-elevated p-4", className)}>
      <div className="mb-3 flex items-center justify-between gap-3">
        <div className="text-sm font-medium">
          {job.status === "running" ? "Processing" : job.status === "queued" ? "Waiting for a worker" : job.status === "succeeded" ? "Processed" : job.status === "failed" ? "Processing failed" : job.status}
          {job.attempt > 1 ? <span className="text-fg-subtle"> · attempt {job.attempt}/{job.max_attempts}</span> : null}
        </div>
        <div className="text-xs tabular-nums text-fg-muted">{Math.round(overall)}%</div>
      </div>
      <div className="mb-3 h-1.5 overflow-hidden rounded-full bg-bg-subtle">
        <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${Math.min(100, overall)}%` }} />
      </div>
      <ol className="flex flex-wrap gap-x-5 gap-y-2">
        {stages.map((s) => (
          <li key={s.stage} className="flex items-center gap-1.5 text-xs">
            <span
              className={cn(
                "flex size-5 items-center justify-center rounded-full border",
                s.status === "done" && "border-success bg-success-soft text-success",
                s.status === "running" && "border-primary bg-primary-soft text-primary",
                s.status === "failed" && "border-danger bg-danger-soft text-danger",
                s.status === "skipped" && "border-border bg-bg-subtle text-fg-subtle",
                s.status === "pending" && "border-border text-fg-subtle",
              )}
              title={
                s.status === "skipped"
                  ? typeof s.metrics.reason === "string"
                    ? `Skipped: ${s.metrics.reason}`
                    : "Reused from the previous run"
                  : s.status
              }
            >
              <Icon status={s.status} />
            </span>
            <span className={cn(s.status === "pending" ? "text-fg-subtle" : "text-fg")}>{STAGE_LABEL[s.stage] ?? s.stage}</span>
            {s.status === "done" && typeof s.metrics.wall_s === "number" ? (
              <span className="text-fg-subtle">{(s.metrics.wall_s as number).toFixed(1)}s</span>
            ) : null}
          </li>
        ))}
      </ol>
      {message ? <p className={cn("mt-3 text-xs", job.status === "failed" ? "text-danger" : "text-fg-muted")}>{message}</p> : null}
      {stages
        .filter((s) => s.status === "skipped" && typeof s.metrics.reason === "string")
        .map((s) => (
          <p key={s.stage} className="mt-2 text-xs text-warning">
            {STAGE_LABEL[s.stage] ?? s.stage} skipped: {s.metrics.reason as string}
          </p>
        ))}
    </div>
  );
}
