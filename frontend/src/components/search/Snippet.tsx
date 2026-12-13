import type { SnippetPart } from "@/lib/search";
import { cn } from "@/lib/utils";

/** Search snippet rendered from server-split parts: matches are <mark>ed, never raw HTML. */
export function Snippet({ parts, className }: { parts: SnippetPart[]; className?: string }) {
  return (
    <span className={className}>
      {parts.map((p, i) =>
        p.hit ? (
          <mark key={i} className={cn("rounded-sm bg-warning-soft px-0.5 font-medium text-fg")}>
            {p.text}
          </mark>
        ) : (
          <span key={i}>{p.text}</span>
        ),
      )}
    </span>
  );
}
