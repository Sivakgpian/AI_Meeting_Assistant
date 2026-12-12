/**
 * Player state shared between the waveform/audio element and the transcript.
 * `activeWordIdx` is updated on every animation frame while playing; segment rows subscribe
 * with selectors so only the row containing the active word re-renders.
 */
import { create } from "zustand";

interface PlayerState {
  duration: number;
  currentTime: number;
  playing: boolean;
  rate: number;
  activeWordIdx: number; // index into the flat word arrays, -1 when none
  seekRequest: { time: number; nonce: number } | null;
  autoFollow: boolean;
  setDuration: (d: number) => void;
  setCurrentTime: (t: number) => void;
  setPlaying: (p: boolean) => void;
  setRate: (r: number) => void;
  setActiveWordIdx: (i: number) => void;
  seek: (time: number) => void;
  toggleAutoFollow: () => void;
  reset: () => void;
}

export const usePlayer = create<PlayerState>((set) => ({
  duration: 0,
  currentTime: 0,
  playing: false,
  rate: 1,
  activeWordIdx: -1,
  seekRequest: null,
  autoFollow: true,
  setDuration: (duration) => set({ duration }),
  setCurrentTime: (currentTime) => set({ currentTime }),
  setPlaying: (playing) => set({ playing }),
  setRate: (rate) => set({ rate }),
  setActiveWordIdx: (activeWordIdx) => set((s) => (s.activeWordIdx === activeWordIdx ? s : { activeWordIdx })),
  seek: (time) => set((s) => ({ seekRequest: { time, nonce: (s.seekRequest?.nonce ?? 0) + 1 } })),
  toggleAutoFollow: () => set((s) => ({ autoFollow: !s.autoFollow })),
  reset: () => set({ duration: 0, currentTime: 0, playing: false, activeWordIdx: -1, seekRequest: null }),
}));

/** Binary search: index of the word active at time t (start <= t < end), or the last word that started before t. */
export function findActiveWord(starts: Float32Array, ends: Float32Array, t: number): number {
  let lo = 0;
  let hi = starts.length - 1;
  if (hi < 0 || t < starts[0]) return -1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (starts[mid] <= t) lo = mid;
    else hi = mid - 1;
  }
  // lo is the last word that started at or before t
  if (t <= ends[lo] + 0.15) return lo; // small grace so highlight does not flicker in gaps
  return lo; // keep the previous word highlighted through pauses
}
