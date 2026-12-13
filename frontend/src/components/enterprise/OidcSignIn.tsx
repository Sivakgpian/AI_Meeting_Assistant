import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { ApiError, setAccessToken } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { exchangeOidcCode, OIDC_ERRORS, useAuthProviders } from "@/lib/enterprise";
import { Spinner } from "@/components/ui/empty";

// A one-time code must be redeemed once, even when React runs effects twice (StrictMode).
const redeemed = new Set<string>();

function ProviderIcon({ id }: { id: string }) {
  if (id === "google") {
    return (
      <svg viewBox="0 0 24 24" className="size-4" aria-hidden>
        <path fill="#4285F4" d="M23.5 12.3c0-.8-.1-1.6-.2-2.3H12v4.4h6.5a5.6 5.6 0 0 1-2.4 3.6v3h3.9c2.3-2.1 3.5-5.2 3.5-8.7Z" />
        <path fill="#34A853" d="M12 24c3.2 0 6-1.1 8-2.9l-3.9-3c-1.1.7-2.5 1.2-4.1 1.2-3.1 0-5.8-2.1-6.7-5H1.3v3.1A12 12 0 0 0 12 24Z" />
        <path fill="#FBBC05" d="M5.3 14.3a7.2 7.2 0 0 1 0-4.6V6.6h-4a12 12 0 0 0 0 10.8l4-3.1Z" />
        <path fill="#EA4335" d="M12 4.8c1.8 0 3.3.6 4.6 1.8l3.4-3.4A12 12 0 0 0 1.3 6.6l4 3.1c.9-2.9 3.6-4.9 6.7-4.9Z" />
      </svg>
    );
  }
  if (id === "microsoft") {
    return (
      <svg viewBox="0 0 24 24" className="size-4" aria-hidden>
        <path fill="#F25022" d="M1 1h10.5v10.5H1z" />
        <path fill="#7FBA00" d="M12.5 1H23v10.5H12.5z" />
        <path fill="#00A4EF" d="M1 12.5h10.5V23H1z" />
        <path fill="#FFB900" d="M12.5 12.5H23V23H12.5z" />
      </svg>
    );
  }
  return null;
}

/** Provider buttons and the return leg of OIDC sign-in (exchanges ?oidc_code for a session). */
export function OidcSignIn({ from }: { from: string }) {
  const providers = useAuthProviders();
  const refreshMe = useAuth((s) => s.refreshMe);
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const code = params.get("oidc_code");
  const errorCode = params.get("oidc_error");
  const [error, setError] = useState<string | null>(errorCode ? (OIDC_ERRORS[errorCode] ?? "Sign-in failed.") : null);
  const [busy, setBusy] = useState(!!code);

  useEffect(() => {
    if (!code || redeemed.has(code)) return;
    redeemed.add(code);
    const next = params.get("next");
    const target = next && next.startsWith("/") && !next.startsWith("//") ? next : from;
    void (async () => {
      try {
        const token = await exchangeOidcCode(code);
        setAccessToken(token.access_token);
        await refreshMe();
        navigate(target, { replace: true });
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Sign-in failed. Please try again.");
        setParams({}, { replace: true });
      } finally {
        setBusy(false);
      }
    })();
  }, [code, from, navigate, params, refreshMe, setParams]);

  const list = providers.data ?? [];
  if (busy) {
    return (
      <div className="flex items-center justify-center gap-2 py-2 text-sm text-fg-muted">
        <Spinner className="size-4" /> Completing sign-in…
      </div>
    );
  }
  if (list.length === 0 && !error) return null;
  return (
    <div className="space-y-3">
      {error ? <p className="rounded-md bg-danger-soft px-3 py-2 text-sm text-danger">{error}</p> : null}
      {list.length ? (
        <>
          <div className="grid gap-2">
            {list.map((p) => (
              <a
                key={p.id}
                href={`${p.start_url}?next=${encodeURIComponent(from)}`}
                className="inline-flex h-9 items-center justify-center gap-2 rounded-md border border-border-strong bg-bg-elevated px-4 text-sm font-medium shadow-sm hover:bg-bg-subtle"
              >
                <ProviderIcon id={p.id} /> Continue with {p.name}
              </a>
            ))}
          </div>
          <div className="flex items-center gap-3 text-xs text-fg-subtle">
            <span className="h-px flex-1 bg-border" /> or use your password <span className="h-px flex-1 bg-border" />
          </div>
        </>
      ) : null}
    </div>
  );
}
