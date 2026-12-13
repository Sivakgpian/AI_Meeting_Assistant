import { useEffect, useRef, useState } from "react";
import { AudioLines, Mic, Square, Trash2, Upload } from "lucide-react";
import { ApiError } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import {
  pickRecorderFormat,
  useDeleteMyVoiceProfile,
  useEnrollVoice,
  useGiveVoiceConsent,
  useMyVoiceProfile,
} from "@/lib/voiceProfiles";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Spinner } from "@/components/ui/empty";
import { useToast } from "@/components/ui/toast";

const TARGET_S = 25;
const AUTO_STOP_S = 30;
const SAMPLE_SENTENCES =
  "Read this aloud at your normal pace: \"Good morning everyone. Today we will review the project plan, " +
  "go through the open action items, and agree on the next steps. I will share the numbers first, then " +
  "we can discuss the budget, the timeline, and who owns each task before Friday.\"";

function errorMessage(err: unknown, fallback: string) {
  return err instanceof ApiError ? err.message : fallback;
}

/** Records a 20-30 s sample with MediaRecorder. Audio stays in the browser until uploaded. */
function useRecorder() {
  const [state, setState] = useState<"idle" | "recording" | "recorded">("idle");
  const [elapsed, setElapsed] = useState(0);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const stream = useRef<MediaStream | null>(null);
  const timer = useRef<number | null>(null);
  const ext = useRef("webm");

  const stopTracks = () => {
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    if (timer.current !== null) window.clearInterval(timer.current);
    timer.current = null;
  };

  const stop = () => {
    if (recorder.current && recorder.current.state !== "inactive") recorder.current.stop();
  };

  const start = async () => {
    setError(null);
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setError("This browser cannot record audio here. Upload a file instead.");
      return;
    }
    try {
      const media = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
      });
      stream.current = media;
      const format = pickRecorderFormat();
      ext.current = format.ext;
      const rec = new MediaRecorder(media, format.mimeType ? { mimeType: format.mimeType } : undefined);
      const chunks: Blob[] = [];
      rec.ondataavailable = (e) => {
        if (e.data.size > 0) chunks.push(e.data);
      };
      rec.onstop = () => {
        stopTracks();
        const result = new Blob(chunks, { type: rec.mimeType || format.mimeType || "audio/webm" });
        setBlob(result);
        setUrl((old) => {
          if (old) URL.revokeObjectURL(old);
          return URL.createObjectURL(result);
        });
        setState("recorded");
      };
      recorder.current = rec;
      const startedAt = Date.now();
      setElapsed(0);
      rec.start(1000);
      setState("recording");
      timer.current = window.setInterval(() => {
        const s = (Date.now() - startedAt) / 1000;
        setElapsed(s);
        if (s >= AUTO_STOP_S) stop();
      }, 250);
    } catch {
      stopTracks();
      setError("Microphone access was denied or no microphone was found.");
    }
  };

  const reset = () => {
    setBlob(null);
    setUrl((old) => {
      if (old) URL.revokeObjectURL(old);
      return null;
    });
    setElapsed(0);
    setState("idle");
  };

  useEffect(
    () => () => {
      if (recorder.current && recorder.current.state !== "inactive") {
        recorder.current.onstop = null;
        recorder.current.stop();
      }
      stream.current?.getTracks().forEach((t) => t.stop());
      if (timer.current !== null) window.clearInterval(timer.current);
    },
    [],
  );

  return { state, elapsed, blob, url, error, start, stop, reset, ext };
}

export function VoiceProfileCard() {
  const toast = useToast();
  const query = useMyVoiceProfile();
  const consent = useGiveVoiceConsent();
  const enroll = useEnrollVoice();
  const remove = useDeleteMyVoiceProfile();
  const rec = useRecorder();
  const [agreed, setAgreed] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const data = query.data;
  const profile = data?.profile ?? null;
  const consented = !!profile && profile.status === "active" && profile.consent_current && !!profile.consent_given_at;

  const upload = async (blob: Blob, filename: string) => {
    try {
      const res = await enroll.mutateAsync({ blob, filename });
      rec.reset();
      toast(
        "success",
        "Voice sample saved",
        `${res.speech_s.toFixed(0)} s of speech used. The audio was deleted after the voiceprint was computed.`,
      );
    } catch (err) {
      toast("error", "Could not use this sample", errorMessage(err, "Try again in a quiet place."));
    }
  };

  return (
    <Card className="lg:col-span-2">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <AudioLines className="size-4" /> Voice profile
        </CardTitle>
        <CardDescription>
          Optional. With your consent, MeetMind recognises your voice in meetings and labels your speech with your name.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5">
        {query.isLoading || !data ? (
          <Spinner />
        ) : !consented ? (
          <div className="space-y-4">
            {profile && !profile.consent_current ? (
              <p className="rounded-md bg-warning-soft px-3 py-2 text-sm text-warning">
                The consent text changed since you agreed. Your profile is not used until you accept the current version.
              </p>
            ) : null}
            <div className="max-h-64 overflow-y-auto whitespace-pre-line rounded-md border border-border bg-bg-subtle p-4 text-sm leading-relaxed scrollbar-thin">
              {data.consent.text}
            </div>
            <p className="text-xs text-fg-subtle">
              Consent version {data.consent.version}. Profiles expire after {data.retention_days} days unless renewed.
            </p>
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-[var(--color-primary)]"
                checked={agreed}
                onChange={(e) => setAgreed(e.target.checked)}
              />
              <span>I have read this and I agree that MeetMind creates a voice profile from me.</span>
            </label>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Button
                disabled={!agreed}
                loading={consent.isPending}
                onClick={() =>
                  void consent
                    .mutateAsync(data.consent.version)
                    .then(() => toast("success", "Consent recorded", "Now record a short voice sample."))
                    .catch((err: unknown) => toast("error", "Could not record consent", errorMessage(err, "Try again.")))
                }
              >
                Give consent
              </Button>
              {profile ? (
                // An existing profile (outdated consent) can always be deleted without re-consenting.
                <Button variant="ghost" className="text-danger" onClick={() => setConfirmDelete(true)}>
                  <Trash2 /> Delete my voice profile
                </Button>
              ) : null}
            </div>
          </div>
        ) : (
          <div className="space-y-5">
            <div className="grid gap-3 text-sm sm:grid-cols-4">
              <div>
                <div className="text-xs text-fg-subtle">Status</div>
                <div className="mt-1">
                  {profile.sample_count > 0 ? <Badge variant="success">Active</Badge> : <Badge variant="warning">No sample yet</Badge>}
                </div>
              </div>
              <div>
                <div className="text-xs text-fg-subtle">Voice samples</div>
                <div className="mt-1 font-medium">
                  {profile.sample_count}
                  <span className="ml-1 text-xs font-normal text-fg-muted">
                    ({profile.enrollment_samples} recorded, {profile.confirmed_samples} from meetings)
                  </span>
                </div>
              </div>
              <div>
                <div className="text-xs text-fg-subtle">Consent given</div>
                <div className="mt-1">{profile.consent_given_at ? formatDate(profile.consent_given_at) : "-"}</div>
              </div>
              <div>
                <div className="text-xs text-fg-subtle">Deleted automatically on</div>
                <div className="mt-1">{profile.retention_until ? formatDate(profile.retention_until, { timeStyle: undefined }) : "-"}</div>
              </div>
            </div>

            {!data.identification_enabled ? (
              <p className="rounded-md bg-info-soft px-3 py-2 text-sm text-info">
                Speaker identification is currently turned off by your administrator.
              </p>
            ) : null}

            <div className="rounded-md border border-border p-4">
              <div className="mb-2 text-sm font-medium">
                {profile.sample_count > 0 ? "Add another sample" : "Record a voice sample"}
              </div>
              <p className="mb-3 text-sm text-fg-muted">{SAMPLE_SENTENCES}</p>
              <p className="mb-3 text-xs text-fg-subtle">
                Aim for about {TARGET_S} seconds in a quiet room ({data.min_sample_s}-{data.max_sample_s} s accepted). Recording stops at {AUTO_STOP_S} s.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                {rec.state === "recording" ? (
                  <Button variant="danger" onClick={rec.stop}>
                    <Square /> Stop ({rec.elapsed.toFixed(0)} s)
                  </Button>
                ) : (
                  <Button variant={rec.state === "recorded" ? "outline" : "default"} onClick={() => void rec.start()} disabled={enroll.isPending}>
                    <Mic /> {rec.state === "recorded" ? "Record again" : "Start recording"}
                  </Button>
                )}
                {rec.state === "recorded" && rec.blob ? (
                  <Button
                    loading={enroll.isPending}
                    disabled={rec.elapsed < data.min_sample_s}
                    onClick={() => void upload(rec.blob!, `voice-sample.${rec.ext.current}`)}
                  >
                    Use this sample
                  </Button>
                ) : null}
                <span className="mx-1 text-xs text-fg-subtle">or</span>
                <Button variant="outline" onClick={() => fileInput.current?.click()} disabled={enroll.isPending || rec.state === "recording"}>
                  <Upload /> Upload a file
                </Button>
                <input
                  ref={fileInput}
                  type="file"
                  accept="audio/*,.wav,.webm,.ogg,.mp3,.m4a,.flac"
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (file) void upload(file, file.name);
                  }}
                />
              </div>
              {rec.state === "recording" ? (
                <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-bg-subtle">
                  <div className="h-full bg-primary transition-[width]" style={{ width: `${Math.min(100, (rec.elapsed / AUTO_STOP_S) * 100)}%` }} />
                </div>
              ) : null}
              {rec.state === "recorded" && rec.url ? (
                <div className="mt-3 space-y-1">
                  <audio controls src={rec.url} className="h-9 w-full max-w-md" />
                  {rec.elapsed < data.min_sample_s ? (
                    <p className="text-xs text-danger">Too short: record at least {data.min_sample_s} seconds.</p>
                  ) : null}
                </div>
              ) : null}
              {enroll.isPending ? <p className="mt-2 text-xs text-fg-muted">Computing your voiceprint, this takes a few seconds...</p> : null}
              {rec.error ? <p className="mt-2 text-xs text-danger">{rec.error}</p> : null}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-4">
              <p className="text-xs text-fg-subtle">
                {data.learn_from_confirmations
                  ? "When someone confirms a speaker in a meeting is you, that voiceprint may be added to improve recognition."
                  : "Only the samples you record here are used."}
              </p>
              <Button variant="ghost" className="text-danger" onClick={() => setConfirmDelete(true)}>
                <Trash2 /> Delete my voice profile
              </Button>
            </div>
          </div>
        )}
      </CardContent>

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent
          title="Delete your voice profile?"
          description="Every stored voiceprint is deleted immediately and your voice is no longer recognised. Speakers already named in past meetings keep their names."
        >
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            <Button
              variant="danger"
              loading={remove.isPending}
              onClick={() =>
                void remove
                  .mutateAsync()
                  .then(() => {
                    setConfirmDelete(false);
                    setAgreed(false);
                    toast("success", "Voice profile deleted");
                  })
                  .catch((err: unknown) => toast("error", "Could not delete", errorMessage(err, "Try again.")))
              }
            >
              <Trash2 /> Delete
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </Card>
  );
}
