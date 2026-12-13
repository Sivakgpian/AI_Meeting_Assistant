import { useState } from "react";
import { Check, Download } from "lucide-react";
import { ApiError } from "@/lib/api";
import { downloadExport, EXPORT_FORMATS, type ExportFormat } from "@/lib/search";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger } from "@/components/ui/dropdown";
import { useToast } from "@/components/ui/toast";

/** Export menu for the meeting page: six formats, optional notes, current or viewed version. */
export function ExportMenu({
  meetingId,
  versionId,
  hasNotes,
  disabled,
}: {
  meetingId: string;
  /** Transcript version being viewed; omitted means the current version. */
  versionId?: string | null;
  hasNotes: boolean;
  disabled?: boolean;
}) {
  const toast = useToast();
  const [includeNotes, setIncludeNotes] = useState(true);
  const [busy, setBusy] = useState<ExportFormat | null>(null);

  const run = async (format: ExportFormat) => {
    setBusy(format);
    try {
      const name = await downloadExport(meetingId, format, { notes: includeNotes, version: versionId });
      toast("success", "Export ready", name);
    } catch (err) {
      toast("error", "Export failed", err instanceof ApiError ? err.message : "Could not export this meeting");
    } finally {
      setBusy(null);
    }
  };

  return (
    <Dropdown>
      <DropdownTrigger asChild>
        <Button variant="outline" size="sm" disabled={disabled} loading={busy !== null} aria-label="Export meeting">
          <Download /> Export
        </Button>
      </DropdownTrigger>
      <DropdownContent className="w-72">
        <DropdownLabel>Download as</DropdownLabel>
        {EXPORT_FORMATS.map((f) => (
          <DropdownItem key={f.format} disabled={busy !== null} onSelect={() => void run(f.format)} className="flex-col items-start gap-0">
            <span className="font-medium">{f.label}</span>
            <span className="text-xs text-fg-muted">
              {f.hint}
              {f.notes && hasNotes && includeNotes ? " · with notes" : ""}
            </span>
          </DropdownItem>
        ))}
        <DropdownSeparator />
        <DropdownItem
          disabled={!hasNotes}
          onSelect={(e) => {
            e.preventDefault(); // keep the menu open while toggling
            setIncludeNotes((v) => !v);
          }}
        >
          <span className={cn("flex size-4 items-center justify-center rounded-sm border border-border-strong", includeNotes && hasNotes && "border-primary bg-primary text-primary-fg")}>
            {includeNotes && hasNotes ? <Check className="size-3 !text-primary-fg" /> : null}
          </span>
          Include meeting notes
        </DropdownItem>
        {versionId ? <p className="px-2 pb-1 text-xs text-fg-subtle">Exports the transcript version you are viewing.</p> : null}
      </DropdownContent>
    </Dropdown>
  );
}
