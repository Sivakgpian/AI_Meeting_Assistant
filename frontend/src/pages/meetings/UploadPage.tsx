import { useRef, useState } from "react";
import { useNavigate } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { FileAudio, UploadCloud, X } from "lucide-react";
import { ApiError, uploadWithProgress } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { meetingKeys, useTeams } from "@/lib/queries";
import type { Job, Meeting, Platform, Visibility } from "@/lib/types";
import { cn } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { PLATFORM_LABEL } from "@/components/meetings/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

const ACCEPT = ".wav,.mp3,.m4a,.aac,.flac,.ogg,.oga,.opus,.webm,.mp4,.mkv,.mov,.wma,.aiff,.amr,.mka,.m4v,audio/*,video/*";

function humanSize(bytes: number) {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${(bytes / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

export function UploadPage() {
  const user = useAuth((s) => s.user)!;
  const teams = useTeams();
  const navigate = useNavigate();
  const toast = useToast();
  const qc = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [title, setTitle] = useState("");
  const [teamId, setTeamId] = useState("");
  const [visibility, setVisibility] = useState<Visibility>("team");
  const [platform, setPlatform] = useState<Platform>("upload");
  const [startsAt, setStartsAt] = useState("");
  const [perSpeaker, setPerSpeaker] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const myTeams = (teams.data ?? []).filter((t) => t.my_role || user.is_org_admin);

  const choose = (f: File | null) => {
    setFile(f);
    setError(null);
    if (f && !title) setTitle(f.name.replace(/\.[^.]+$/, ""));
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    if (title.trim()) form.append("title", title.trim());
    if (teamId) form.append("team_id", teamId);
    form.append("visibility", teamId ? visibility : "private");
    form.append("platform", platform);
    if (startsAt) form.append("starts_at", new Date(startsAt).toISOString());
    form.append("per_speaker_channels", String(perSpeaker));
    abortRef.current = new AbortController();
    setProgress(0);
    setError(null);
    try {
      const result = await uploadWithProgress<{ meeting: Meeting; job: Job }>("/uploads", form, setProgress, abortRef.current.signal);
      qc.invalidateQueries({ queryKey: meetingKeys.all });
      toast("success", "Upload complete", "Processing has started.");
      navigate(`/meetings/${result.meeting.id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed");
      setProgress(null);
    }
  };

  return (
    <>
      <PageHeader title="Upload a recording" description="Audio or video from any platform. The original file is kept untouched; processing starts right away." />
      <form onSubmit={submit} className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <Card>
          <CardContent className="p-5">
            <div
              className={cn(
                "flex min-h-56 flex-col items-center justify-center rounded-lg border-2 border-dashed p-6 text-center transition-colors",
                dragging ? "border-primary bg-primary-soft/40" : "border-border-strong",
                file && "border-solid",
              )}
              onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => { e.preventDefault(); setDragging(false); choose(e.dataTransfer.files[0] ?? null); }}
            >
              <input ref={inputRef} type="file" accept={ACCEPT} className="hidden" onChange={(e) => choose(e.target.files?.[0] ?? null)} />
              {file ? (
                <div className="flex items-center gap-3">
                  <span className="flex size-11 items-center justify-center rounded-md bg-primary-soft text-primary"><FileAudio className="size-5" /></span>
                  <div className="text-left">
                    <div className="font-medium">{file.name}</div>
                    <div className="text-xs text-fg-muted">{humanSize(file.size)} · {file.type || "unknown type"}</div>
                  </div>
                  {progress === null ? (
                    <Button type="button" variant="ghost" size="icon" onClick={() => choose(null)} aria-label="Remove file"><X /></Button>
                  ) : null}
                </div>
              ) : (
                <>
                  <span className="mb-3 flex size-12 items-center justify-center rounded-full bg-bg-subtle text-fg-muted"><UploadCloud className="size-6" /></span>
                  <p className="text-sm font-medium">Drag a recording here</p>
                  <p className="mt-1 text-xs text-fg-muted">WAV, MP3, M4A, FLAC, OGG, WebM, MP4, MKV, MOV. Up to 4 GB.</p>
                  <Button type="button" variant="outline" size="sm" className="mt-4" onClick={() => inputRef.current?.click()}>Choose file</Button>
                </>
              )}
            </div>
            {progress !== null ? (
              <div className="mt-4">
                <div className="mb-1 flex justify-between text-xs text-fg-muted">
                  <span>{progress < 1 ? "Uploading" : "Finishing"}</span>
                  <span>{Math.round(progress * 100)}%</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-bg-subtle">
                  <div className="h-full bg-primary transition-[width]" style={{ width: `${progress * 100}%` }} />
                </div>
              </div>
            ) : null}
            {error ? <p className="mt-3 text-sm text-danger">{error}</p> : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Details</CardTitle>
            <CardDescription>Who can see this meeting and where it took place.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Field label="Title" htmlFor="title">
              <Input id="title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Daily standup" maxLength={300} />
            </Field>
            <Field label="Team" htmlFor="team" hint={teamId ? undefined : "Without a team only you and org admins can see it."}>
              <Select id="team" value={teamId} onChange={(e) => setTeamId(e.target.value)}>
                <option value="">No team (private)</option>
                {myTeams.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </Select>
            </Field>
            {teamId ? (
              <Field label="Visibility" htmlFor="visibility">
                <Select id="visibility" value={visibility} onChange={(e) => setVisibility(e.target.value as Visibility)}>
                  <option value="team">Team members</option>
                  <option value="private">Only me and org admins</option>
                </Select>
              </Field>
            ) : null}
            <Field label="Platform" htmlFor="platform">
              <Select id="platform" value={platform} onChange={(e) => setPlatform(e.target.value as Platform)}>
                {Object.entries(PLATFORM_LABEL).map(([k, v]) => (
                  <option key={k} value={k}>{v}</option>
                ))}
              </Select>
            </Field>
            <Field label="Meeting time" htmlFor="starts" hint="Optional; defaults to now.">
              <Input id="starts" type="datetime-local" value={startsAt} onChange={(e) => setStartsAt(e.target.value)} />
            </Field>
            <label className="flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-0.5 size-4 accent-[var(--primary)]" checked={perSpeaker} onChange={(e) => setPerSpeaker(e.target.checked)} />
              <span>
                Each audio channel is a separate speaker
                <span className="block text-xs text-fg-muted">For multi-track recordings; channels are transcribed separately and never downmixed.</span>
              </span>
            </label>
            <Button type="submit" className="w-full" disabled={!file || progress !== null} loading={progress !== null}>
              <UploadCloud /> Upload and transcribe
            </Button>
          </CardContent>
        </Card>
      </form>
    </>
  );
}
