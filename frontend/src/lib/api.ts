/**
 * API client. Access token lives in memory; the refresh token is an httpOnly cookie that the
 * server rotates. A 401 triggers one silent refresh and a retry.
 */

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;
  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export const API_BASE = "/api/v1";
const CSRF_HEADER = { "X-Requested-With": "MeetMind" };

let accessToken: string | null = null;
let refreshPromise: Promise<boolean> | null = null;
const listeners = new Set<(token: string | null) => void>();

export function getAccessToken() {
  return accessToken;
}

export function setAccessToken(token: string | null) {
  accessToken = token;
  listeners.forEach((l) => l(token));
}

export function onAccessTokenChange(listener: (token: string | null) => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export async function parseError(res: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    /* empty body */
  }
  if (body && typeof body === "object" && "error" in body) {
    const err = (body as { error: { code: string; message: string; details?: Record<string, unknown> } }).error;
    return new ApiError(res.status, err.code, err.message, err.details ?? {});
  }
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    const message = Array.isArray(detail)
      ? detail.map((d: { msg?: string; loc?: string[] }) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg}`).join("; ")
      : String(detail);
    return new ApiError(res.status, "validation_error", message);
  }
  return new ApiError(res.status, "http_error", res.statusText || `HTTP ${res.status}`);
}

/** Try to obtain a fresh access token using the refresh cookie. Deduplicated. */
export async function refreshAccessToken(): Promise<boolean> {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const res = await fetch(`${API_BASE}/auth/refresh`, {
          method: "POST",
          headers: CSRF_HEADER,
          credentials: "include",
        });
        if (!res.ok) {
          setAccessToken(null);
          return false;
        }
        const data = (await res.json()) as { access_token: string };
        setAccessToken(data.access_token);
        return true;
      } catch {
        setAccessToken(null);
        return false;
      } finally {
        refreshPromise = null;
      }
    })();
  }
  return refreshPromise;
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  /** Skip the automatic refresh-and-retry on 401 (used by auth endpoints). */
  noRetry?: boolean;
  /** Raw body (FormData / Blob) is sent as-is. */
  raw?: boolean;
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, noRetry, raw, headers, ...rest } = options;
  const doFetch = async () => {
    const h = new Headers(headers);
    if (accessToken) h.set("Authorization", `Bearer ${accessToken}`);
    h.set("X-Requested-With", "MeetMind");
    let payload: BodyInit | undefined;
    if (body !== undefined) {
      if (raw) payload = body as BodyInit;
      else {
        h.set("Content-Type", "application/json");
        payload = JSON.stringify(body);
      }
    }
    return fetch(`${API_BASE}${path}`, { ...rest, headers: h, body: payload, credentials: "include" });
  };

  let res = await doFetch();
  if (res.status === 401 && !noRetry) {
    const ok = await refreshAccessToken();
    if (ok) res = await doFetch();
  }
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

/** Multipart upload with progress (fetch has no upload progress; XHR does). */
export function uploadWithProgress<T>(
  path: string,
  form: FormData,
  onProgress: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_BASE}${path}`);
    xhr.withCredentials = true;
    if (accessToken) xhr.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    xhr.setRequestHeader("X-Requested-With", "MeetMind");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(JSON.parse(xhr.responseText) as T);
      } else {
        let err: ApiError;
        try {
          const body = JSON.parse(xhr.responseText) as { error?: { code: string; message: string } };
          err = new ApiError(xhr.status, body.error?.code ?? "http_error", body.error?.message ?? xhr.statusText);
        } catch {
          err = new ApiError(xhr.status, "http_error", xhr.statusText || `HTTP ${xhr.status}`);
        }
        reject(err);
      }
    };
    xhr.onerror = () => reject(new ApiError(0, "network_error", "Upload failed: network error"));
    xhr.onabort = () => reject(new ApiError(0, "aborted", "Upload cancelled"));
    signal?.addEventListener("abort", () => xhr.abort());
    xhr.send(form);
  });
}

export const http = {
  get: <T>(path: string, options?: RequestOptions) => api<T>(path, { ...options, method: "GET" }),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    api<T>(path, { ...options, method: "POST", body }),
  patch: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    api<T>(path, { ...options, method: "PATCH", body }),
  put: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    api<T>(path, { ...options, method: "PUT", body }),
  delete: <T>(path: string, options?: RequestOptions) => api<T>(path, { ...options, method: "DELETE" }),
};
