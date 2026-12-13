import { useState } from "react";
import { Link2, Share2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import {
  type ShareLinkCreated,
  useCreateShareLink,
  useRevokeShareLink,
  useShareLinks,
} from "@/lib/enterprise";
import { formatDate, relativeTime } from "@/lib/utils";
import { CopyButton } from "@/components/enterprise/ApiKeysCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

function Check({ label, checked, onChange, hint }: { label: string; checked: boolean; onChange: (v: boolean) => void; hint?: string }) {
  return (
    <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-border p-2.5 hover:bg-bg-subtle">
      <input type="checkbox" className="mt-0.5 size-4 accent-primary" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>
        <span className="block text-sm font-medium">{label}</span>
        {hint ? <span className="block text-xs text-fg-muted">{hint}</span> : null}
      </span>
    </label>
  );
}

/** "Share" button + dialog on the meeting page (shown to users who can edit the meeting). */
export function ShareButton({ meetingId }: { meetingId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        <Share2 /> Share
      </Button>
      {open ? <ShareDialog meetingId={meetingId} open={open} onOpenChange={setOpen} /> : null}
    </>
  );
}

function ShareDialog({ meetingId, open, onOpenChange }: { meetingId: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const links = useShareLinks(meetingId, open);
  const create = useCreateShareLink(meetingId);
  const revoke = useRevokeShareLink(meetingId);
  const toast = useToast();
  const [days, setDays] = useState("7");
  const [notes, setNotes] = useState(true);
  const [transcript, setTranscript] = useState(true);
  const [audio, setAudio] = useState(false);
  const [created, setCreated] = useState<ShareLinkCreated | null>(null);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const link = await create.mutateAsync({
        expires_in_days: Number(days),
        include_notes: notes,
        include_transcript: transcript,
        include_audio: audio,
      });
      setCreated(link);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the link");
    }
  };

  const doRevoke = async (id: string) => {
    try {
      await revoke.mutateAsync(id);
      if (created?.id === id) setCreated(null);
      toast("success", "Link revoked", "Anyone opening it now sees an error.");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not revoke the link");
    }
  };

  const active = (links.data ?? []).filter((l) => l.active);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Share this meeting"
        description="Anyone with the link can read what you include, without signing in. Links always expire and every view is logged."
        className="max-w-xl"
      >
        {created ? (
          <div className="mb-5 space-y-2 rounded-md border border-success/40 bg-success-soft/40 p-3">
            <div className="text-sm font-medium">Link created. Copy it now; it is not shown again.</div>
            <div className="break-all rounded bg-bg-elevated p-2 font-mono text-xs">{created.url}</div>
            <div className="flex justify-end gap-2">
              <CopyButton value={created.url} label="Copy link" />
              <Button size="sm" variant="ghost" onClick={() => setCreated(null)}>Create another</Button>
            </div>
          </div>
        ) : (
          <form onSubmit={submit} className="mb-5 space-y-3">
            <div className="grid gap-2 sm:grid-cols-3">
              <Check label="Notes" hint="Summary, decisions, action items" checked={notes} onChange={setNotes} />
              <Check label="Transcript" hint="Speaker-labelled text" checked={transcript} onChange={setTranscript} />
              <Check label="Audio" hint="Playable recording" checked={audio} onChange={setAudio} />
            </div>
            <div className="flex flex-wrap items-end gap-3">
              <Field label="Expires after" htmlFor="share-days" className="w-44">
                <Select id="share-days" value={days} onChange={(e) => setDays(e.target.value)}>
                  <option value="1">1 day</option>
                  <option value="7">7 days</option>
                  <option value="14">14 days</option>
                  <option value="30">30 days (maximum)</option>
                </Select>
              </Field>
              <Button type="submit" loading={create.isPending} disabled={!notes && !transcript && !audio}>
                <Link2 /> Create link
              </Button>
            </div>
            {error ? <p className="text-sm text-danger">{error}</p> : null}
          </form>
        )}

        <div>
          <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-fg-subtle">Active links</div>
          {links.isLoading ? (
            <p className="text-sm text-fg-muted">Loading…</p>
          ) : active.length === 0 ? (
            <p className="text-sm text-fg-muted">No active links.</p>
          ) : (
            <ul className="max-h-64 divide-y divide-border overflow-y-auto">
              {active.map((l) => (
                <li key={l.id} className="flex flex-wrap items-center gap-2 py-2.5">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap gap-1">
                      {l.include_notes ? <Badge>Notes</Badge> : null}
                      {l.include_transcript ? <Badge>Transcript</Badge> : null}
                      {l.include_audio ? <Badge>Audio</Badge> : null}
                    </div>
                    <div className="mt-1 text-xs text-fg-muted">
                      Expires {formatDate(l.expires_at)} · {l.view_count} view{l.view_count === 1 ? "" : "s"}
                      {l.last_viewed_at ? ` (last ${relativeTime(l.last_viewed_at)})` : ""}
                      {l.created_by_name ? ` · by ${l.created_by_name}` : ""}
                    </div>
                  </div>
                  <Button size="sm" variant="ghost" loading={revoke.isPending && revoke.variables === l.id} onClick={() => void doRevoke(l.id)}>
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
