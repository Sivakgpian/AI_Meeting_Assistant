import { useCallback, useEffect, useRef, useState } from "react";
import { Pause, Play, Rewind, FastForward, Volume2, VolumeX } from "lucide-react";
import { usePlayer } from "@/lib/player";
import type { Peaks } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";
import { Button } from "@/components/ui/button";

const RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];

function drawWaveform(canvas: HTMLCanvasElement, peaks: Peaks | undefined, progress: number, dark: boolean) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const dpr = window.devicePixelRatio || 1;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
    canvas.width = width * dpr;
    canvas.height = height * dpr;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const mid = height / 2;
  const played = dark ? "oklch(68% 0.17 262)" : "oklch(52% 0.19 262)";
  const rest = dark ? "oklch(36% 0.016 260)" : "oklch(82% 0.01 260)";
  if (!peaks || peaks.length === 0) {
    ctx.fillStyle = rest;
    ctx.fillRect(0, mid - 1, width, 2);
    return;
  }
  const n = peaks.length;
  const splitX = Math.floor(progress * width);
  for (let x = 0; x < width; x++) {
    const i0 = Math.floor((x / width) * n);
    const i1 = Math.max(i0 + 1, Math.floor(((x + 1) / width) * n));
    let mn = 0;
    let mx = 0;
    for (let i = i0; i < i1 && i < n; i++) {
      if (peaks.min[i] < mn) mn = peaks.min[i];
      if (peaks.max[i] > mx) mx = peaks.max[i];
    }
    const top = mid - (mx / 127) * (mid - 2);
    const bottom = mid - (mn / 127) * (mid - 2);
    ctx.fillStyle = x < splitX ? played : rest;
    ctx.fillRect(x, top, 1, Math.max(1, bottom - top));
  }
}

export function WaveformPlayer({
  src,
  peaks,
  className,
  onError,
}: {
  src: string | null | undefined;
  peaks: Peaks | undefined;
  className?: string;
  onError?: () => void;
}) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rafRef = useRef<number | null>(null);
  const [muted, setMuted] = useState(false);
  const { playing, rate, duration, currentTime, seekRequest } = usePlayer();
  const setPlaying = usePlayer((s) => s.setPlaying);
  const setDuration = usePlayer((s) => s.setDuration);
  const setCurrentTime = usePlayer((s) => s.setCurrentTime);
  const setRate = usePlayer((s) => s.setRate);
  const seek = usePlayer((s) => s.seek);

  // Apply seek requests from the transcript.
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio || !seekRequest) return;
    audio.currentTime = seekRequest.time;
    setCurrentTime(seekRequest.time);
    if (audio.paused) void audio.play().catch(() => {});
  }, [seekRequest, setCurrentTime]);

  useEffect(() => {
    if (audioRef.current) audioRef.current.playbackRate = rate;
  }, [rate]);

  // Smooth time updates while playing.
  useEffect(() => {
    const tick = () => {
      const audio = audioRef.current;
      if (audio && !audio.paused) setCurrentTime(audio.currentTime);
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
    };
  }, [setCurrentTime]);

  const redraw = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const dark = document.documentElement.classList.contains("dark");
    const progress = duration > 0 ? currentTime / duration : 0;
    drawWaveform(canvas, peaks, progress, dark);
  }, [peaks, currentTime, duration]);

  useEffect(() => {
    redraw();
  }, [redraw]);

  useEffect(() => {
    const obs = new ResizeObserver(() => redraw());
    if (canvasRef.current) obs.observe(canvasRef.current);
    return () => obs.disconnect();
  }, [redraw]);

  const toggle = () => {
    const audio = audioRef.current;
    if (!audio) return;
    if (audio.paused) void audio.play().catch(() => {});
    else audio.pause();
  };

  const skip = (delta: number) => {
    const audio = audioRef.current;
    if (!audio) return;
    seek(Math.max(0, Math.min(audio.duration || duration, audio.currentTime + delta)));
  };

  const onCanvasClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const frac = (e.clientX - rect.left) / rect.width;
    if (duration > 0) seek(frac * duration);
  };

  // Keyboard shortcuts (ignored while typing in inputs).
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) return;
      if (e.key === " ") {
        e.preventDefault();
        toggle();
      } else if (e.key === "ArrowLeft" || e.key.toLowerCase() === "j") skip(-10);
      else if (e.key === "ArrowRight" || e.key.toLowerCase() === "l") skip(10);
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [duration]);

  return (
    <div className={cn("rounded-lg border border-border bg-bg-elevated p-3", className)}>
      <audio
        ref={audioRef}
        src={src ?? undefined}
        preload="metadata"
        muted={muted}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 0)}
        onDurationChange={(e) => setDuration(e.currentTarget.duration || 0)}
        onEnded={() => setPlaying(false)}
        onError={onError}
      />
      <canvas ref={canvasRef} className="h-20 w-full cursor-pointer" onClick={onCanvasClick} aria-label="Waveform; click to seek" />
      <div className="mt-2 flex items-center gap-2">
        <Button variant="ghost" size="icon" onClick={() => skip(-10)} aria-label="Back 10 seconds" title="Back 10 s (J)">
          <Rewind />
        </Button>
        <Button size="icon" onClick={toggle} aria-label={playing ? "Pause" : "Play"} title="Play/pause (Space)" disabled={!src}>
          {playing ? <Pause /> : <Play />}
        </Button>
        <Button variant="ghost" size="icon" onClick={() => skip(10)} aria-label="Forward 10 seconds" title="Forward 10 s (L)">
          <FastForward />
        </Button>
        <span className="ml-2 font-mono text-xs tabular-nums text-fg-muted">
          {formatDuration(currentTime)} / {formatDuration(duration)}
        </span>
        <div className="ml-auto flex items-center gap-1">
          <select
            value={rate}
            onChange={(e) => setRate(Number(e.target.value))}
            className="h-8 rounded-md border border-border bg-bg-elevated px-2 text-xs"
            aria-label="Playback speed"
          >
            {RATES.map((r) => (
              <option key={r} value={r}>
                {r}×
              </option>
            ))}
          </select>
          <Button variant="ghost" size="icon" onClick={() => setMuted((m) => !m)} aria-label={muted ? "Unmute" : "Mute"}>
            {muted ? <VolumeX /> : <Volume2 />}
          </Button>
        </div>
      </div>
    </div>
  );
}
