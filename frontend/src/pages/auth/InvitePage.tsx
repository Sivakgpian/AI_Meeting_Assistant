import { useState } from "react";
import { useNavigate, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { ApiError, http } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { InvitePreview } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PageLoader } from "@/components/ui/empty";
import { Field, Input } from "@/components/ui/input";

export function InvitePage() {
  const { token = "" } = useParams();
  const acceptInvite = useAuth((s) => s.acceptInvite);
  const navigate = useNavigate();
  const preview = useQuery({
    queryKey: ["invite", token],
    queryFn: () => http.get<InvitePreview>(`/auth/invites/${token}`, { noRetry: true }),
    retry: false,
  });
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (preview.isLoading) return <PageLoader />;
  if (preview.isError || !preview.data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-xl">This invite is not valid</CardTitle>
          <CardDescription>
            {preview.error instanceof ApiError ? preview.error.message : "The link may have expired or already been used."} Ask your
            admin for a new one.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (password !== confirm) {
      setError("Passwords do not match");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await acceptInvite(token, { name, password });
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not accept invite");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Join {preview.data.org_name}</CardTitle>
        <CardDescription>
          You were invited as <span className="font-medium text-fg">{preview.data.email}</span>
          {preview.data.team_name ? (
            <>
              {" "}
              to the team <span className="font-medium text-fg">{preview.data.team_name}</span>
            </>
          ) : null}
          .
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Your name" htmlFor="name">
            <Input id="name" required value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" autoFocus />
          </Field>
          <Field label="Password" htmlFor="password" hint="At least 10 characters with mixed case or digits.">
            <Input id="password" type="password" required minLength={10} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" />
          </Field>
          <Field label="Confirm password" htmlFor="confirm" error={error}>
            <Input id="confirm" type="password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" aria-invalid={!!error} />
          </Field>
          <Button type="submit" className="w-full" loading={busy}>
            Create account
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
