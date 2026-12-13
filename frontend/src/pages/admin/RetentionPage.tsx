import { useEffect, useState } from "react";
import { AlertTriangle, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { type RetentionRun, useRetention, useRunRetention, useUpdateRetention } from "@/lib/enterprise";
import { formatDate } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { PageLoader } from "@/components/ui/empty";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

const PRESETS = ["30", "90", "180", "365", "730"];

export function RetentionPage() {
  const retention = useRetention();
  const update = useUpdateRetention();
  const run = useRunRetention();
  const toast = useToast();
  const [mode, setMode] = useState<string>("forever");
  const [custom, setCustom] = useState("90");
  const [confirmSave, setConfirmSave] = useState(false);
  const [confirmRun, setConfirmRun] = useState(false);
  const [lastRun, setLastRun] = useState<RetentionRun | null>(null);

  useEffect(() => {
    const days = retention.data?.retention_days;
    if (days == null) setMode("forever");
    else if (PRESETS.includes(String(days))) setMode(String(days));
    else {
      setMode("custom");
      setCustom(String(days));
    }
  }, [retention.data?.retention_days]);

  const chosen: number | null = mode === "forever" ? null : mode === "custom" ? Number(custom) : Number(mode);
  const unchanged = chosen === (retention.data?.retention_days ?? null);
  const invalid = chosen !== null && (!Number.isInteger(chosen) || chosen < 1);

  const save = async () => {
    try {
      const res = await update.mutateAsync(chosen);
      toast(
        "success",
        "Retention saved",
        res.retention_days ? `${res.meetings_affected_now} meeting(s) will be deleted at the next daily run.` : "Meetings are kept forever.",
      );
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not save");
    } finally {
      setConfirmSave(false);
    }
  };

  const runNow = async () => {
    try {
      const report = await run.mutateAsync();
      setLastRun(report);
      toast(report.errors.length ? "error" : "success", `Deleted ${report.meetings_deleted} meeting(s)`);
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Retention run failed");
    } finally {
      setConfirmRun(false);
    }
  };

  if (retention.isLoading) return <PageLoader />;
  const r = retention.data;

  return (
    <>
      <PageHeader title="Data retention" description="How long recordings, transcripts and notes are kept." />
      <div className="grid gap-6 lg:grid-cols-[1.3fr_1fr]">
        <Card>
          <CardHeader>
            <CardTitle>Retention period</CardTitle>
            <CardDescription>
              Meetings older than this are permanently deleted once a day: audio files, transcripts, speakers, notes, action
              items, share links and processing history. Each deletion is written to the audit log.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap items-end gap-3">
              <Field label="Keep meetings" htmlFor="retention-mode" className="w-56">
                <Select id="retention-mode" value={mode} onChange={(e) => setMode(e.target.value)}>
                  <option value="forever">Forever</option>
                  <option value="30">30 days</option>
                  <option value="90">90 days</option>
                  <option value="180">180 days</option>
                  <option value="365">1 year</option>
                  <option value="730">2 years</option>
                  <option value="custom">Custom…</option>
                </Select>
              </Field>
              {mode === "custom" ? (
                <Field label="Days" htmlFor="retention-days" className="w-28">
                  <Input id="retention-days" type="number" min={1} max={36500} value={custom} onChange={(e) => setCustom(e.target.value)} />
                </Field>
              ) : null}
              <Button disabled={unchanged || invalid} onClick={() => (chosen === null ? void save() : setConfirmSave(true))} loading={update.isPending}>
                Save
              </Button>
            </div>
            <div className="flex items-start gap-2 rounded-md border border-warning/50 bg-warning-soft/50 p-3 text-sm">
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" />
              <span>
                Deletion cannot be undone. Shortening the period deletes every meeting that is already older at the next run.
                Meetings that are being recorded or processed are skipped until they finish.
              </span>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Status</CardTitle>
            <CardDescription>The worker runs retention once a day.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div className="flex justify-between gap-4">
              <span className="text-fg-muted">Current policy</span>
              <span className="font-medium">{r?.retention_days ? `${r.retention_days} days` : "Keep forever"}</span>
            </div>
            <div className="flex justify-between gap-4">
              <span className="text-fg-muted">Due for deletion now</span>
              <span className="font-medium tabular-nums">{r?.meetings_affected_now ?? 0} meeting(s)</span>
            </div>
            <div className="flex justify-between gap-4">
              <span className="text-fg-muted">Last run</span>
              <span>{r?.last_run_at ? formatDate(r.last_run_at) : "Not yet"}</span>
            </div>
            <Button variant="outline" size="sm" onClick={() => setConfirmRun(true)} loading={run.isPending}>
              <Trash2 /> Run now
            </Button>
            {lastRun ? (
              <p className="text-xs text-fg-muted">
                Deleted {lastRun.meetings_deleted} meeting(s) and {lastRun.objects_deleted} file(s); purged {lastRun.share_links_purged} expired share
                link(s) and {lastRun.api_keys_purged} old API key(s)
                {lastRun.speaker_profiles_purged != null ? `; ${lastRun.speaker_profiles_purged} expired voice profile(s)` : ""}.
                {lastRun.errors.length ? ` ${lastRun.errors.length} error(s): ${lastRun.errors.join("; ")}` : ""}
              </p>
            ) : null}
          </CardContent>
        </Card>
      </div>

      <Dialog open={confirmSave} onOpenChange={setConfirmSave}>
        <DialogContent title="Change the retention period?" description={`Meetings older than ${chosen} days will be permanently deleted at the next daily run.`}>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setConfirmSave(false)}>Cancel</Button>
            <Button variant="danger" onClick={() => void save()} loading={update.isPending}>Save policy</Button>
          </div>
        </DialogContent>
      </Dialog>
      <Dialog open={confirmRun} onOpenChange={setConfirmRun}>
        <DialogContent
          title="Delete expired meetings now?"
          description={r?.retention_days ? `${r.meetings_affected_now} meeting(s) older than ${r.retention_days} days will be deleted permanently.` : "No retention period is set, so no meetings are deleted; expired share links and old API keys are purged."}
        >
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setConfirmRun(false)}>Cancel</Button>
            <Button variant="danger" onClick={() => void runNow()} loading={run.isPending}>Delete now</Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
