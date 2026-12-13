import { useState } from "react";
import { Link } from "react-router";
import { CheckSquare, UserRound } from "lucide-react";
import { useActionItems, type ActionItemFilters } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { ActionItemRow } from "@/components/meetings/ActionItemRow";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { EmptyState, PageLoader } from "@/components/ui/empty";

const PAGE = 50;
const STATUSES: { value: NonNullable<ActionItemFilters["status"]>; label: string }[] = [
  { value: "open", label: "Open" },
  { value: "done", label: "Done" },
  { value: "dismissed", label: "Dismissed" },
  { value: "all", label: "All" },
];

function FilterChip({ active, onClick, children, ...rest }: React.ButtonHTMLAttributes<HTMLButtonElement> & { active: boolean }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors focus-visible:ring-2 focus-visible:ring-ring/40",
        active ? "border-transparent bg-primary text-primary-fg" : "border-border-strong bg-bg-elevated text-fg-muted hover:bg-bg-subtle hover:text-fg",
      )}
      {...rest}
    >
      {children}
    </button>
  );
}

export function ActionItemsPage() {
  const [status, setStatus] = useState<NonNullable<ActionItemFilters["status"]>>("open");
  const [mine, setMine] = useState(false);
  const [offset, setOffset] = useState(0);
  const items = useActionItems({ status, mine, limit: PAGE, offset });
  const total = items.data?.total ?? 0;

  const setFilter = (patch: { status?: typeof status; mine?: boolean }) => {
    if (patch.status !== undefined) setStatus(patch.status);
    if (patch.mine !== undefined) setMine(patch.mine);
    setOffset(0);
  };

  return (
    <>
      <PageHeader title="Action items" description="Everything that was agreed in the meetings you can see. Tick items off as they get done." />
      <div className="mb-4 flex flex-wrap items-center gap-2" role="group" aria-label="Filters">
        {STATUSES.map((s) => (
          <FilterChip key={s.value} active={status === s.value} onClick={() => setFilter({ status: s.value })}>{s.label}</FilterChip>
        ))}
        <span className="mx-1 h-5 w-px bg-border" aria-hidden />
        <FilterChip active={mine} onClick={() => setFilter({ mine: !mine })} title="Only items assigned to me">
          <UserRound className="size-3.5" /> Mine
        </FilterChip>
        <span className="ml-auto text-xs text-fg-subtle">{items.data ? `${total} item${total === 1 ? "" : "s"}` : ""}</span>
      </div>

      {items.isLoading ? (
        <PageLoader />
      ) : items.isError ? (
        <EmptyState title="Could not load action items" description="Try again in a moment." />
      ) : !items.data || items.data.items.length === 0 ? (
        <EmptyState
          icon={CheckSquare}
          title={mine ? "Nothing assigned to you" : status === "open" ? "No open action items" : "No action items match"}
          description={mine ? "Items appear here once a meeting's notes name you as the owner or someone assigns one to you." : "Action items are extracted from meeting notes once a transcript has been summarised."}
          action={
            <Button asChild variant="outline">
              <Link to="/meetings">Browse meetings</Link>
            </Button>
          }
        />
      ) : (
        <Card>
          <CardContent className="px-5 py-1">
            <ul className="divide-y divide-border">
              {items.data.items.map((item) => <ActionItemRow key={item.id} item={item} showMeeting />)}
            </ul>
          </CardContent>
        </Card>
      )}

      {total > PAGE ? (
        <div className="mt-4 flex items-center justify-between text-sm text-fg-muted">
          <span>{`${Math.min(offset + 1, total)}–${Math.min(offset + PAGE, total)} of ${total}`}</span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
            <Button variant="outline" size="sm" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
          </div>
        </div>
      ) : null}
    </>
  );
}
