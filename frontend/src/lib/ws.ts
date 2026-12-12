/**
 * Live progress over WebSocket. One connection per tab; components subscribe to meeting
 * channels and read the latest event from the store. Reconnects with backoff and re-subscribes.
 */
import { useEffect } from "react";
import { create } from "zustand";
import { getAccessToken, onAccessTokenChange } from "@/lib/api";
import type { ProgressEvent } from "@/lib/types";

interface WsState {
  connected: boolean;
  events: Record<string, ProgressEvent>; // keyed by meeting id
  setEvent: (e: ProgressEvent) => void;
  setConnected: (c: boolean) => void;
}

export const useProgressStore = create<WsState>((set) => ({
  connected: false,
  events: {},
  setEvent: (e) => set((s) => ({ events: { ...s.events, [e.meeting_id]: e } })),
  setConnected: (connected) => set({ connected }),
}));

let socket: WebSocket | null = null;
let retry = 0;
let timer: number | null = null;
const wanted = new Map<string, number>(); // channel -> refcount
const subscribed = new Set<string>();

function wsUrl(token: string) {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}/api/v1/ws?token=${encodeURIComponent(token)}`;
}

function flushSubscriptions() {
  if (!socket || socket.readyState !== WebSocket.OPEN) return;
  for (const ch of wanted.keys()) {
    if (!subscribed.has(ch)) {
      socket.send(JSON.stringify({ sub: ch }));
      subscribed.add(ch);
    }
  }
  for (const ch of [...subscribed]) {
    if (!wanted.has(ch)) {
      socket.send(JSON.stringify({ unsub: ch }));
      subscribed.delete(ch);
    }
  }
}

function connect() {
  const token = getAccessToken();
  if (!token || wanted.size === 0) return;
  if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) return;
  socket = new WebSocket(wsUrl(token));
  socket.onopen = () => {
    retry = 0;
    useProgressStore.getState().setConnected(true);
    subscribed.clear();
    flushSubscriptions();
  };
  socket.onmessage = (msg) => {
    try {
      const event = JSON.parse(msg.data) as ProgressEvent;
      if (event.type === "pong") return;
      useProgressStore.getState().setEvent(event);
    } catch {
      /* ignore malformed */
    }
  };
  socket.onclose = () => {
    useProgressStore.getState().setConnected(false);
    socket = null;
    subscribed.clear();
    if (wanted.size > 0) {
      const delay = Math.min(30_000, 1000 * 2 ** retry++);
      timer = window.setTimeout(connect, delay);
    }
  };
  socket.onerror = () => socket?.close();
}

function disconnectIfIdle() {
  if (wanted.size === 0 && socket) {
    socket.close();
    socket = null;
  }
  if (wanted.size === 0 && timer) {
    clearTimeout(timer);
    timer = null;
  }
}

onAccessTokenChange((token) => {
  if (!token && socket) socket.close();
  else if (token) connect();
});

export function subscribeChannel(channel: string) {
  wanted.set(channel, (wanted.get(channel) ?? 0) + 1);
  connect();
  flushSubscriptions();
  return () => {
    const n = (wanted.get(channel) ?? 1) - 1;
    if (n <= 0) wanted.delete(channel);
    else wanted.set(channel, n);
    flushSubscriptions();
    disconnectIfIdle();
  };
}

/** Subscribe to a meeting's progress channel while mounted; returns the latest event. */
export function useMeetingProgress(meetingId: string | null | undefined, active = true) {
  useEffect(() => {
    if (!meetingId || !active) return;
    return subscribeChannel(`meeting:${meetingId}`);
  }, [meetingId, active]);
  return useProgressStore((s) => (meetingId ? s.events[meetingId] : undefined));
}
