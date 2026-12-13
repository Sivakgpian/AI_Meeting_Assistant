import { useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useSetupStatus } from "@/lib/queries";
import { OidcSignIn } from "@/components/enterprise/OidcSignIn";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";

export function LoginPage() {
  const login = useAuth((s) => s.login);
  const setup = useSetupStatus();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (setup.data?.needs_setup) return <Navigate to="/setup" replace />;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
      const from = (location.state as { from?: string } | null)?.from ?? "/";
      navigate(from, { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not sign in");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Sign in</CardTitle>
        <CardDescription>Use your work email and password.</CardDescription>
      </CardHeader>
      <CardContent>
        <div className="mb-4 empty:hidden">
          <OidcSignIn from={(location.state as { from?: string } | null)?.from ?? "/"} />
        </div>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Email" htmlFor="email">
            <Input id="email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
          </Field>
          <Field label="Password" htmlFor="password" error={error}>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              aria-invalid={!!error}
            />
          </Field>
          <Button type="submit" className="w-full" loading={busy}>
            Sign in
          </Button>
          <p className="text-center text-xs text-fg-subtle">
            {setup.data?.allow_registration ? (
              <>
                New here? <Link to="/register" className="text-primary hover:underline">Create an account</Link>
              </>
            ) : (
              "Need an account? Ask an organization admin for an invite link."
            )}
          </p>
        </form>
      </CardContent>
    </Card>
  );
}
