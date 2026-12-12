import { useState } from "react";
import { Navigate, useNavigate } from "react-router";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useSetupStatus } from "@/lib/queries";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PageLoader } from "@/components/ui/empty";
import { Field, Input } from "@/components/ui/input";

export function SetupPage() {
  const setup = useSetupStatus();
  const doSetup = useAuth((s) => s.setup);
  const navigate = useNavigate();
  const [form, setForm] = useState({ org_name: "", name: "", email: "", password: "", confirm: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (setup.isLoading) return <PageLoader />;
  if (setup.data && !setup.data.needs_setup) return <Navigate to="/login" replace />;

  const update = (key: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm((f) => ({ ...f, [key]: e.target.value }));

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (form.password !== form.confirm) {
      setError("Passwords do not match");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await doSetup({ org_name: form.org_name, name: form.name, email: form.email, password: form.password });
      navigate("/", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Setup failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">Set up MeetMind</CardTitle>
        <CardDescription>
          Create your organization and the first administrator account. After this step, new people join by invitation only.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Organization name" htmlFor="org">
            <Input id="org" required minLength={2} value={form.org_name} onChange={update("org_name")} placeholder="FlowIQ" autoFocus />
          </Field>
          <Field label="Your name" htmlFor="name">
            <Input id="name" required value={form.name} onChange={update("name")} autoComplete="name" />
          </Field>
          <Field label="Work email" htmlFor="email">
            <Input id="email" type="email" required value={form.email} onChange={update("email")} autoComplete="email" />
          </Field>
          <Field label="Password" htmlFor="password" hint="At least 10 characters with mixed case or digits.">
            <Input id="password" type="password" required minLength={10} value={form.password} onChange={update("password")} autoComplete="new-password" />
          </Field>
          <Field label="Confirm password" htmlFor="confirm" error={error}>
            <Input id="confirm" type="password" required value={form.confirm} onChange={update("confirm")} autoComplete="new-password" aria-invalid={!!error} />
          </Field>
          <Button type="submit" className="w-full" loading={busy}>
            Create organization
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}
