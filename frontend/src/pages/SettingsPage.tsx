import { useState } from "react";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useChangePassword, useUpdateUser } from "@/lib/queries";
import { useTheme } from "@/lib/theme";
import { PageHeader } from "@/app/shell";
import { VoiceProfileCard } from "@/components/settings/VoiceProfileCard";
import { ApiKeysCard } from "@/components/enterprise/ApiKeysCard"; // Phase 7
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

export function SettingsPage() {
  const user = useAuth((s) => s.user)!;
  const refreshMe = useAuth((s) => s.refreshMe);
  const { theme, setTheme } = useTheme();
  const toast = useToast();
  const updateUser = useUpdateUser();
  const changePassword = useChangePassword();
  const [name, setName] = useState(user.name);
  const [pw, setPw] = useState({ current: "", next: "", confirm: "" });
  const [pwError, setPwError] = useState<string | null>(null);

  const saveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await updateUser.mutateAsync({ id: user.id, name });
      await refreshMe();
      toast("success", "Profile saved");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not save profile");
    }
  };

  const savePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwError(null);
    if (pw.next !== pw.confirm) {
      setPwError("Passwords do not match");
      return;
    }
    try {
      await changePassword.mutateAsync({ current_password: pw.current, new_password: pw.next });
      setPw({ current: "", next: "", confirm: "" });
      toast("success", "Password changed", "Other sessions were signed out.");
    } catch (err) {
      setPwError(err instanceof ApiError ? err.message : "Could not change password");
    }
  };

  return (
    <>
      <PageHeader title="Settings" description="Your profile, password, and appearance." />
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Profile</CardTitle>
            <CardDescription>{user.email}</CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={saveProfile} className="space-y-4">
              <Field label="Name" htmlFor="name">
                <Input id="name" required value={name} onChange={(e) => setName(e.target.value)} />
              </Field>
              <Button type="submit" loading={updateUser.isPending} disabled={name.trim() === user.name}>Save</Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Appearance</CardTitle>
            <CardDescription>Theme follows your system by default.</CardDescription>
          </CardHeader>
          <CardContent>
            <Field label="Theme" htmlFor="theme">
              <Select id="theme" value={theme} onChange={(e) => setTheme(e.target.value as "light" | "dark" | "system")} className="max-w-xs">
                <option value="system">System</option>
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </Select>
            </Field>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Password</CardTitle>
            <CardDescription>Changing your password signs out every other session.</CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={savePassword} className="grid gap-4 sm:grid-cols-3">
              <Field label="Current password" htmlFor="pw-current">
                <Input id="pw-current" type="password" required autoComplete="current-password" value={pw.current} onChange={(e) => setPw((p) => ({ ...p, current: e.target.value }))} />
              </Field>
              <Field label="New password" htmlFor="pw-next">
                <Input id="pw-next" type="password" required minLength={10} autoComplete="new-password" value={pw.next} onChange={(e) => setPw((p) => ({ ...p, next: e.target.value }))} />
              </Field>
              <Field label="Confirm new password" htmlFor="pw-confirm" error={pwError}>
                <Input id="pw-confirm" type="password" required autoComplete="new-password" value={pw.confirm} onChange={(e) => setPw((p) => ({ ...p, confirm: e.target.value }))} aria-invalid={!!pwError} />
              </Field>
              <div className="sm:col-span-3">
                <Button type="submit" loading={changePassword.isPending}>Change password</Button>
              </div>
            </form>
          </CardContent>
        </Card>

        <VoiceProfileCard />

        <ApiKeysCard />
      </div>
    </>
  );
}
