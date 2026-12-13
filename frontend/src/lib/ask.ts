/**
 * "Ask this meeting": POST /meetings/{id}/ask answers as a Server-Sent Events stream
 * (`token` chunks, then `done` with citations, or `error`). The JSON client cannot stream, so this
 * uses fetch with the same auth header, CSRF header and credentials as api.ts, refreshing the
 * access token once on a 401. Non-2xx responses (422 when the LLM is not configured, 404 without a
 * transcript) reject with an ApiError before any token arrives.
 */
import { API_BASE, ApiError, getAccessToken, parseError, refreshAccessToken } from "@/lib/api";
import type { AskCitation } from "@/lib/types";

export interface AskHandlers {
  onToken: (text: string) => void;
  onDone: (citations: AskCitation[]) => void;
  onError: (message: string) => void;
  signal?: AbortSignal;
}

interface Frame {
  event: string;
  data: string;
}

/** Split complete SSE frames off the front of `buffer`; the remainder is returned as `rest`. */
export function parseSseFrames(buffer: string): { frames: Frame[]; rest: string } {
  const normalised = buffer.replace(/\r\n/g, "\n");
  const parts = normalised.split("\n\n");
  const rest = parts.pop() ?? "";
  const frames: Frame[] = [];
  for (const part of parts) {
    let event = "message";
    const data: string[] = [];
    for (const line of part.split("\n")) {
      if (line.startsWith(":")) continue; // comment / keep-alive
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    if (data.length > 0) frames.push({ event, data: data.join("\n") });
  }
  return { frames, rest };
}

function dispatch(frame: Frame, handlers: AskHandlers): boolean {
  let payload: unknown;
  try {
    payload = JSON.parse(frame.data);
  } catch {
    return false;
  }
  const obj = (payload ?? {}) as Record<string, unknown>;
  switch (frame.event) {
    case "token":
      if (typeof obj.text === "string") handlers.onToken(obj.text);
      return false;
    case "done": {
      const raw = Array.isArray(obj.citations) ? (obj.citations as Record<string, unknown>[]) : [];
      const citations: AskCitation[] = raw
        .filter((c) => typeof c.start_s === "number")
        .map((c) => ({ start_s: c.start_s as number, label: typeof c.label === "string" ? c.label : "" }));
      handlers.onDone(citations);
      return true;
    }
    case "error":
      handlers.onError(typeof obj.message === "string" ? obj.message : "The answer could not be generated");
      return true;
    default:
      return false;
  }
}

/**
 * Streams the answer to `question`. Resolves when the stream ends (or is aborted via `signal`);
 * rejects with an ApiError for a non-2xx response and with the fetch error on a network failure.
 */
export async function askMeeting(meetingId: string, question: string, handlers: AskHandlers): Promise<void> {
  const doFetch = () => {
    const headers = new Headers({ "Content-Type": "application/json", "X-Requested-With": "MeetMind", Accept: "text/event-stream" });
    const token = getAccessToken();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    return fetch(`${API_BASE}/meetings/${meetingId}/ask`, {
      method: "POST",
      headers,
      body: JSON.stringify({ question }),
      credentials: "include",
      signal: handlers.signal,
    });
  };

  let res: Response;
  try {
    res = await doFetch();
    if (res.status === 401) {
      const ok = await refreshAccessToken();
      if (ok) res = await doFetch();
    }
  } catch (err) {
    if (handlers.signal?.aborted) return;
    throw err;
  }
  if (!res.ok) throw await parseError(res);
  if (!res.body) throw new ApiError(0, "stream_error", "The server did not stream a response");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finished = false;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const { frames, rest } = parseSseFrames(buffer);
      buffer = rest;
      for (const frame of frames) {
        if (dispatch(frame, handlers)) finished = true;
      }
      if (finished) break;
    }
    if (!finished) {
      // Flush a trailing frame that lacked the final blank line.
      const { frames } = parseSseFrames(buffer + "\n\n");
      for (const frame of frames) if (dispatch(frame, handlers)) finished = true;
      if (!finished && !handlers.signal?.aborted) handlers.onError("The connection closed before the answer was complete");
    }
  } catch (err) {
    if (handlers.signal?.aborted) return;
    throw err;
  } finally {
    try {
      await reader.cancel();
    } catch {
      /* already closed */
    }
  }
}
