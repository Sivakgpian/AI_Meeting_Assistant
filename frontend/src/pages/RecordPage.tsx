import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { Mic, MonitorSpeaker, Pause, Play, ShieldCheck, Square, Trash2, UploadCloud } from "lucide-react";
import { ApiError, uploadWithProgress } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { meetingKeys, useTeams } from "@/lib/queries";
import type { Job, Meeting, Platform, Visibility } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { PLATFORM_LABEL } from "@/components/meetings/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

const CONSENT_STATEMENT = "Everyone in this meeting knows it is being recorded";

type Phase = "idle" | "recording" | "paused" | "stopped";

/** Preferred container/codec first; the server accepts all of these (uploads allow-list). */
const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];

function pickMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined;
  return MIME_CANDIDATES.find((m) => MediaRecorder.isTypeSupported(m));
}

function extensionFor(mime: string): string {
  if (mime.startsWith("audio/ogg")) return ".ogg";
  if (mime.startsWith("audio/mp4")) return ".m4a";
  return ".webm";
}

function defaultTitle() {
  const d = new Date();
  return `Recording ${d.toLocaleDateString()} ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
}

interface Capture {
  recorder: MediaRecorder;
  context: AudioContext;
  analyser: AnalyserNode;
  streams: MediaStream[];
}

export function RecordPage() {
  const user = useAuth((s) => s.user)!;
  const teams = useTeams();
  const navigate = useNavigate();
  const toast = useToast();
  const qc = useQueryClient();

  const [consent, setConsent] = useState(false);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [includeTab, setIncludeTab] = useState(false);
  const [phase, setPhase] = useState<Phase>("idle");
  const [elapsed, setElapsed] = useState(0);
  const [level, setLevel] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [blob, setBlob] = useState<Blob | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [teamId, setTeamId] = useState("");
  const [visibility, setVisibility] = useState<Visibility>("team");
  const [platform, setPlatform] = useState<Platform>("in_person");
  const [progress, setProgress] = useState<number | null>(null);

  const captureRef = useRef<Capture | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const startedRef = useRef<{ at: number; accumulated: number }>({ at: 0, accumulated: 0 });
  const consentAtRef = useRef<string>("");
  const rafRef = useRef<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const supported = typeof window !== "undefined" && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== "undefined";
  const tabAudioSupported = supported && typeof navigator.mediaDevices.getDisplayMedia === "function";
  const myTeams = (teams.data ?? []).filter((t) => t.my_role || user.is_org_admin);

  const refreshDevices = useCallback(async () => {
    if (!supported) return;
    const all = await navigator.mediaDevices.enumerateDevices();
    const inputs = all.filter((d) => d.kind === "audioinput");
    setDevices(inputs);
    setDeviceId((current) => (current && inputs.some((d) => d.deviceId === current) ? current : (inputs[0]?.deviceId ?? "")));
  }, [supported]);

  useEffect(() => {
    void refreshDevices();
    if (!supported) return;
    navigator.mediaDevices.addEventListener("devicechange", refreshDevices);
    return () => navigator.mediaDevices.removeEventListener("devicechange", refreshDevices);
  }, [refreshDevices, supported]);

  const releaseCapture = useCallback(() => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    rafRef.current = null;
    const capture = captureRef.current;
    captureRef.current = null;
    if (!capture) return;
    capture.streams.forEach((s) => s.getTracks().forEach((t) => t.stop()));
    if (capture.context.state !== "closed") capture.context.close().catch(() => undefined);
    setLevel(0);
  }, []);

  // Release devices when leaving the page; warn before closing the tab mid-recording.
  useEffect(() => () => releaseCapture(), [releaseCapture]);
  useEffect(() => {
    if (phase !== "recording" && phase !== "paused") return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [phase]);

  // Timer.
  useEffect(() => {
    if (phase !== "recording") return;
    const id = window.setInterval(() => {
      const s = startedRef.current;
      setElapsed((s.accumulated + (Date.now() - s.at)) / 1000);
    }, 250);
    return () => window.clearInterval(id);
  }, [phase]);

  useEffect(() => () => {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  const meter = useCallback((analyser: AnalyserNode) => {
    const data = new Uint8Array(analyser.fftSize);
    const tick = () => {
      analyser.getByteTimeDomainData(data);
      let sum = 0;
      for (const v of data) {
        const x = (v - 128) / 128;
        sum += x * x;
      }
      const rms = Math.sqrt(sum / data.length);
      setLevel(Math.min(1, rms * 3));
      rafRef.current = requestAnimationFrame(tick);
    };
    tick();
  }, []);

  const start = async () => {
    setError(null);
    if (!consent) {
      setError("Confirm that everyone knows the meeting is being recorded.");
      return;
    }
    const streams: MediaStream[] = [];
    // Created synchronously inside the click handler (user activation): an AudioContext created
    // after the permission prompts can start "suspended", which would record silence.
    const context = new AudioContext();
    try {
      const mic = await navigator.mediaDevices.getUserMedia({
        audio: { deviceId: deviceId ? { exact: deviceId } : undefined, echoCancellation: true, noiseSuppression: true },
      });
      streams.push(mic);
      void refreshDevices(); // labels become available after permission
      let tab: MediaStream | null = null;
      if (includeTab) {
        tab = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
        streams.push(tab);
        tab.getVideoTracks().forEach((t) => t.stop()); // audio only
        if (tab.getAudioTracks().length === 0) {
          toast("info", "No tab audio shared", "Tick \"Share tab audio\" in the browser dialog. Recording the microphone only.");
        }
      }
      // Mix microphone and tab audio into one track (Web Audio), and tap it for the meter.
      if (context.state === "suspended") await context.resume();
      const destination = context.createMediaStreamDestination();
      const analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      for (const s of streams) {
        if (s.getAudioTracks().length === 0) continue;
        const source = context.createMediaStreamSource(s);
        source.connect(destination);
        source.connect(analyser);
      }
      const mimeType = pickMimeType();
      const recorder = new MediaRecorder(destination.stream, { ...(mimeType ? { mimeType } : {}), audioBitsPerSecond: 64000 });
      chunksRef.current = [];
      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };
      recorder.onstop = () => {
        const type = recorder.mimeType || mimeType || "audio/webm";
        const result = new Blob(chunksRef.current, { type });
        setBlob(result);
        setPreviewUrl(URL.createObjectURL(result));
        releaseCapture();
      };
      // The shared tab can end the capture from the browser UI.
      tab?.getAudioTracks().forEach((t) =>
        t.addEventListener("ended", () => toast("info", "Tab sharing stopped", "Recording continues with the microphone.")),
      );
      captureRef.current = { recorder, context, analyser, streams };
      consentAtRef.current = new Date().toISOString();
      recorder.start(1000); // 1 s chunks: a crash loses at most a second
      startedRef.current = { at: Date.now(), accumulated: 0 };
      setElapsed(0);
      setBlob(null);
      setPreviewUrl(null);
      setTitle((t) => t || defaultTitle());
      setPhase("recording");
      meter(analyser);
    } catch (err) {
      streams.forEach((s) => s.getTracks().forEach((t) => t.stop()));
      if (context.state !== "closed") context.close().catch(() => undefined);
      releaseCapture();
      const name = err instanceof DOMException ? err.name : "";
      setError(
        name === "NotAllowedError"
          ? "Microphone or screen access was denied. Allow it in the browser and try again."
          : name === "NotFoundError"
            ? "No microphone found."
            : `Could not start recording: ${err instanceof Error ? err.message : String(err)}`,
      );
    }
  };

  const pause = () => {
    const c = captureRef.current;
    if (!c || c.recorder.state !== "recording") return;
    c.recorder.pause();
    startedRef.current.accumulated += Date.now() - startedRef.current.at;
    setPhase("paused");
  };

  const resume = () => {
    const c = captureRef.current;
    if (!c || c.recorder.state !== "paused") return;
    c.recorder.resume();
    startedRef.current.at = Date.now();
    setPhase("recording");
  };

  const stop = () => {
    const c = captureRef.current;
    if (!c) return;
    if (c.recorder.state === "recording") startedRef.current.accumulated += Date.now() - startedRef.current.at;
    setElapsed(startedRef.current.accumulated / 1000);
    c.recorder.stop();
    setPhase("stopped");
  };

  const discard = () => {
    setBlob(null);
    setPreviewUrl(null);
    setElapsed(0);
    setPhase("idle");
    setProgress(null);
  };

  const upload = async () => {
    if (!blob) return;
    const type = blob.type || "audio/webm";
    const name = `recording-${new Date().toISOString().replace(/[:.]/g, "-")}${extensionFor(type)}`;
    const form = new FormData();
    form.append("file", new File([blob], name, { type }));
    form.append("title", title.trim() || defaultTitle());
    if (teamId) form.append("team_id", teamId);
    form.append("visibility", teamId ? visibility : "private");
    form.append("platform", platform);
    form.append("source", "browser");
    form.append(
      "consent_notice",
      `Recorded in the browser by ${user.name}, who confirmed before recording: "${CONSENT_STATEMENT}." (${consentAtRef.current})`,
    );
    abortRef.current = new AbortController();
    setProgress(0);
    setError(null);
    try {
      const result = await uploadWithProgress<{ meeting: Meeting; job: Job }>("/uploads", form, setProgress, abortRef.current.signal);
      void qc.invalidateQueries({ queryKey: meetingKeys.all });
      toast("success", "Recording uploaded", "Processing has started.");
      navigate(`/meetings/${result.meeting.id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Upload failed");
      setProgress(null);
    }
  };

  const busy = phase === "recording" || phase === "paused";

  if (!supported) {
    return (
      <>
        <PageHeader title="Record in the browser" />
        <Card>
          <CardContent className="p-5 text-sm text-fg-muted">
            This browser cannot record audio (MediaRecorder is unavailable, or the page is not served over HTTPS/localhost). Use a current Chrome, Edge or Firefox, or upload a recording instead.
          </CardContent>
        </Card>
      </>
    );
  }

  return (
    <>
      <PageHeader
        title="Record in the browser"
        description="For in-person meetings or calls without the bot. Audio stays in this tab until you upload it; the original file is kept untouched."
      />
      <div className="grid gap-6 lg:grid-cols-[1fr_360px]">
        <Card>
          <CardContent className="space-y-5 p-5">
            <div className={cn("rounded-lg border p-4", consent ? "border-success bg-success-soft/40" : "border-warning bg-warning-soft/40")}>
              <div className="flex gap-3">
                <ShieldCheck className={cn("mt-0.5 size-5 shrink-0", consent ? "text-success" : "text-warning")} />
                <div className="text-sm">
                  <p className="font-medium">Recording consent</p>
                  <p className="mt-1 text-fg-muted">
                    Recording people without their knowledge is illegal in many places. Tell everyone before you start, and stop if anyone objects.
                  </p>
                  <label className="mt-3 flex items-start gap-2">
                    <input
                      type="checkbox"
                      className="mt-0.5 size-4 accent-[var(--primary)]"
                      checked={consent}
                      disabled={busy}
                      onChange={(e) => setConsent(e.target.checked)}
                      required
                    />
                    <span className="font-medium">{CONSENT_STATEMENT}</span>
                  </label>
                </div>
              </div>
            </div>

            <div className="flex flex-col items-center gap-4 py-4">
              <div className="font-mono text-4xl tabular-nums" aria-live="polite">{formatDuration(elapsed)}</div>
              <div className="h-2 w-full max-w-sm overflow-hidden rounded-full bg-bg-subtle" aria-label="Input level">
                <div
                  className={cn("h-full transition-[width] duration-75", level > 0.85 ? "bg-danger" : "bg-success")}
                  style={{ width: `${Math.round(level * 100)}%` }}
                />
              </div>
              <div className="text-xs text-fg-muted">
                {phase === "recording" ? "Recording" : phase === "paused" ? "Paused" : phase === "stopped" ? "Stopped" : "Ready"}
              </div>
              <div className="flex flex-wrap justify-center gap-2">
                {phase === "idle" ? (
                  <Button size="lg" onClick={() => void start()} disabled={!consent}>
                    <Mic /> Start recording
                  </Button>
                ) : null}
                {phase === "recording" ? (
                  <Button variant="outline" onClick={pause}>
                    <Pause /> Pause
                  </Button>
                ) : null}
                {phase === "paused" ? (
                  <Button variant="outline" onClick={resume}>
                    <Play /> Resume
                  </Button>
                ) : null}
                {busy ? (
                  <Button variant="danger" onClick={stop}>
                    <Square /> Stop
                  </Button>
                ) : null}
              </div>
            </div>

            {phase === "stopped" && previewUrl ? (
              <div className="space-y-3">
                <audio controls src={previewUrl} className="w-full" />
                {progress !== null ? (
                  <div>
                    <div className="mb-1 flex justify-between text-xs text-fg-muted">
                      <span>{progress < 1 ? "Uploading" : "Finishing"}</span>
                      <span>{Math.round(progress * 100)}%</span>
                    </div>
                    <div className="h-1.5 overflow-hidden rounded-full bg-bg-subtle">
                      <div className="h-full bg-primary transition-[width]" style={{ width: `${progress * 100}%` }} />
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}
            {error ? <p className="text-sm text-danger">{error}</p> : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Setup</CardTitle>
            <CardDescription>Choose inputs before you start.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Field label="Microphone" htmlFor="mic" hint={devices.some((d) => d.label) ? undefined : "Names appear after you allow microphone access."}>
              <Select id="mic" value={deviceId} onChange={(e) => setDeviceId(e.target.value)} disabled={busy}>
                {devices.length === 0 ? <option value="">Default microphone</option> : null}
                {devices.map((d, i) => (
                  <option key={d.deviceId || i} value={d.deviceId}>{d.label || `Microphone ${i + 1}`}</option>
                ))}
              </Select>
            </Field>
            {tabAudioSupported ? (
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 accent-[var(--primary)]"
                  checked={includeTab}
                  disabled={busy}
                  onChange={(e) => setIncludeTab(e.target.checked)}
                />
                <span>
                  <span className="inline-flex items-center gap-1"><MonitorSpeaker className="size-4" /> Include tab or system audio</span>
                  <span className="block text-xs text-fg-muted">For a call in another tab: pick it and tick "Share tab audio". Mixed with your microphone.</span>
                </span>
              </label>
            ) : null}
            <Field label="Title" htmlFor="rec-title">
              <Input id="rec-title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} placeholder="Design review" />
            </Field>
            <Field label="Team" htmlFor="rec-team" hint={teamId ? undefined : "Without a team only you and org admins can see it."}>
              <Select id="rec-team" value={teamId} onChange={(e) => setTeamId(e.target.value)}>
                <option value="">No team (private)</option>
                {myTeams.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </Select>
            </Field>
            {teamId ? (
              <Field label="Visibility" htmlFor="rec-visibility">
                <Select id="rec-visibility" value={visibility} onChange={(e) => setVisibility(e.target.value as Visibility)}>
                  <option value="team">Team members</option>
                  <option value="private">Only me and org admins</option>
                </Select>
              </Field>
            ) : null}
            <Field label="Where" htmlFor="rec-platform">
              <Select id="rec-platform" value={platform} onChange={(e) => setPlatform(e.target.value as Platform)}>
                {(["in_person", "meet", "teams", "zoom", "other"] as Platform[]).map((p) => (
                  <option key={p} value={p}>{PLATFORM_LABEL[p]}</option>
                ))}
              </Select>
            </Field>
            {phase === "stopped" ? (
              <div className="flex gap-2">
                <Button className="flex-1" onClick={() => void upload()} disabled={!blob || progress !== null} loading={progress !== null}>
                  <UploadCloud /> Upload and transcribe
                </Button>
                <Button variant="outline" size="icon" onClick={discard} disabled={progress !== null} aria-label="Discard recording">
                  <Trash2 />
                </Button>
              </div>
            ) : null}
          </CardContent>
        </Card>
      </div>
    </>
  );
}
