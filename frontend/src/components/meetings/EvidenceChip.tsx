import { AlertTriangle, CheckCircle2, Clock } from "lucide-react";
import { Link } from "react-router";
import { cn, formatDuration } from "@/lib/utils";
import { Tooltip } from "@/components/ui/tooltip";

const chipBase =
  "inline-flex items-center gap-1 whitespace-nowrap rounded-full border border-transparent px-2 py-0.5 text-xs font-medium [&_svg]:size-3 [&_svg]:shrink-0";

/**
 * A timestamp chip. With `onSeek` it seeks the player on this page; otherwise it links to the
 * meeting page with a deep link (`?t=`), for lists shown away from the player.
 */
export function TimeChip({
  seconds,
  label,
  onSeek,
  meetingId,
  title,
  className,
}: {
  seconds: number;
  label?: string;
  onSeek?: (t: number) => void;
  meetingId?: string;
  title?: string;
  className?: string;
}) {
  const text = label ?? formatDuration(seconds);
  const cls = cn(chipBase, "bg-primary-soft text-primary hover:brightness-95 focus-visible:ring-2 focus-visible:ring-ring/40 tabular-nums", className);
  if (onSeek) {
    return (
      <button type="button" className={cls} onClick={() => onSeek(seconds)} title={title ?? `Jump to ${text}`}>
        <Clock /> {text}
      </button>
    );
  }
  if (meetingId) {
    return (
      <Link to={`/meetings/${meetingId}?t=${Math.floor(seconds)}`} className={cls} title={title ?? `Open the meeting at ${text}`}>
        <Clock /> {text}
      </Link>
    );
  }
  return (
    <span className={cn(chipBase, "bg-bg-subtle text-fg-muted tabular-nums", className)}>
      <Clock /> {text}
    </span>
  );
}

/**
 * Evidence badge: "verified" seeks to the quote when clicked; "unverified" shows the quote the
 * model gave in a tooltip so the reader can judge it.
 */
export function EvidenceChip({
  quote,
  startS,
  verified,
  onSeek,
  meetingId,
  className,
}: {
  quote: string | null | undefined;
  startS: number | null | undefined;
  verified: boolean;
  onSeek?: (t: number) => void;
  meetingId?: string;
  className?: string;
}) {
  const quoteText = quote?.trim() ? `“${quote.trim()}”` : null;
  if (verified && startS !== null && startS !== undefined) {
    const cls = cn(chipBase, "bg-success-soft text-success hover:brightness-95 focus-visible:ring-2 focus-visible:ring-ring/40 tabular-nums", className);
    const inner = (
      <>
        <CheckCircle2 /> verified · {formatDuration(startS)}
      </>
    );
    const trigger = onSeek ? (
      <button type="button" className={cls} onClick={() => onSeek(startS)} aria-label={`Verified quote at ${formatDuration(startS)}; jump there`}>
        {inner}
      </button>
    ) : meetingId ? (
      <Link to={`/meetings/${meetingId}?t=${Math.floor(startS)}`} className={cls} aria-label={`Verified quote at ${formatDuration(startS)}; open the meeting there`}>
        {inner}
      </Link>
    ) : (
      <span className={cls} tabIndex={0}>{inner}</span>
    );
    return quoteText ? <Tooltip content={quoteText}>{trigger}</Tooltip> : trigger;
  }
  if (verified) {
    return (
      <span className={cn(chipBase, "bg-success-soft text-success", className)}>
        <CheckCircle2 /> verified
      </span>
    );
  }
  const warn = (
    <span className={cn(chipBase, "bg-warning-soft text-warning cursor-help focus-visible:ring-2 focus-visible:ring-ring/40", className)} tabIndex={0} aria-label="Unverified quote">
      <AlertTriangle /> unverified
    </span>
  );
  return (
    <Tooltip content={quoteText ? <>This quote was not found in the transcript: {quoteText}</> : "The model gave no quote for this."}>
      {warn}
    </Tooltip>
  );
}
