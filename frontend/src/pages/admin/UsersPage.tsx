import { useState } from "react";
import { Copy, Link2, MailPlus, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useCreateInvite, useInvites, useRevokeInvite, useTeams, useUpdateUser, useUsers } from "@/lib/queries";
import type { TeamRole } from "@/lib/types";
import { formatDate, relativeTime } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { PageLoader } from "@/components/ui/empty";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

function InviteDialog() {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState<{ email: string; is_org_admin: boolean; team_id: string; team_role: TeamRole }>({
    email: "",
    is_org_admin: false,
    team_id: "",
    team_role: "member",
  });
  const [link, setLink] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const teams = useTeams();
  const create = useCreateInvite();
  const toast = useToast();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const invite = await create.mutateAsync({
        email: form.email,
        is_org_admin: form.is_org_admin,
        team_id: form.team_id || null,
        team_role: form.team_id ? form.team_role : null,
      });
      setLink(invite.link ?? null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create invite");
    }
  };

  const copy = async () => {
    if (!link) return;
    await navigator.clipboard.writeText(link);
    toast("success", "Invite link copied");
  };

  const reset = () => {
    setForm({ email: "", is_org_admin: false, team_id: "", team_role: "member" });
    setLink(null);
    setError(null);
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) reset(); }}>
      <DialogTrigger asChild>
        <Button>
          <MailPlus /> Invite
        </Button>
      </DialogTrigger>
      <DialogContent title="Invite someone" description="Share the generated link with them. It expires in 7 days.">
        {link ? (
          <div className="space-y-4">
            <div className="rounded-md border border-border bg-bg-subtle p-3">
              <div className="mb-1 text-xs font-medium text-fg-muted">Invite link for {form.email}</div>
              <code className="block break-all font-mono text-xs">{link}</code>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setOpen(false)}>Done</Button>
              <Button onClick={() => void copy()}>
                <Copy /> Copy link
              </Button>
            </div>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-4">
            <Field label="Email" htmlFor="inv-email" error={error}>
              <Input id="inv-email" type="email" required value={form.email} onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))} autoFocus />
            </Field>
            <Field label="Team" htmlFor="inv-team" hint="Optional: add them to a team right away.">
              <Select id="inv-team" value={form.team_id} onChange={(e) => setForm((f) => ({ ...f, team_id: e.target.value }))}>
                <option value="">No team</option>
                {(teams.data ?? []).map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </Select>
            </Field>
            {form.team_id ? (
              <Field label="Team role" htmlFor="inv-role">
                <Select id="inv-role" value={form.team_role} onChange={(e) => setForm((f) => ({ ...f, team_role: e.target.value as TeamRole }))}>
                  <option value="member">Member</option>
                  <option value="team_admin">Team admin</option>
                </Select>
              </Field>
            ) : null}
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={form.is_org_admin} onChange={(e) => setForm((f) => ({ ...f, is_org_admin: e.target.checked }))} />
              Organization admin (can manage everyone and all settings)
            </label>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
              <Button type="submit" loading={create.isPending}>Create invite link</Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function UsersPage() {
  const me = useAuth((s) => s.user)!;
  const users = useUsers();
  const invites = useInvites();
  const revoke = useRevokeInvite();
  const updateUser = useUpdateUser();
  const toast = useToast();

  const toggle = async (id: string, patch: { is_org_admin?: boolean; is_active?: boolean }) => {
    try {
      await updateUser.mutateAsync({ id, ...patch });
      toast("success", "Updated");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not update user");
    }
  };

  return (
    <>
      <PageHeader title="People & invites" description="Manage accounts, admin rights, and pending invitations." actions={<InviteDialog />} />
      {users.isLoading ? (
        <PageLoader />
      ) : (
        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>People</CardTitle>
              <CardDescription>{users.data?.length ?? 0} accounts</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-fg-subtle">
                    <tr className="border-b border-border">
                      <th className="pb-2 pr-4 font-medium">Person</th>
                      <th className="pb-2 pr-4 font-medium">Teams</th>
                      <th className="pb-2 pr-4 font-medium">Last sign-in</th>
                      <th className="pb-2 pr-4 font-medium">Org admin</th>
                      <th className="pb-2 font-medium">Active</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {(users.data ?? []).map((u) => {
                      const isMe = u.id === me.id;
                      return (
                        <tr key={u.id}>
                          <td className="py-3 pr-4">
                            <div className="flex items-center gap-3">
                              <Avatar name={u.name} />
                              <div className="min-w-0">
                                <div className="truncate font-medium">{u.name}{isMe ? <span className="text-fg-subtle"> (you)</span> : null}</div>
                                <div className="truncate text-xs text-fg-subtle">{u.email}</div>
                              </div>
                            </div>
                          </td>
                          <td className="py-3 pr-4">
                            <div className="flex flex-wrap gap-1">
                              {u.teams.length === 0 ? <span className="text-xs text-fg-subtle">None</span> : null}
                              {u.teams.map((t) => (
                                <Badge key={t.team_id} variant={t.role === "team_admin" ? "primary" : "default"}>{t.team_name}</Badge>
                              ))}
                            </div>
                          </td>
                          <td className="py-3 pr-4 text-fg-muted">{u.last_login_at ? relativeTime(u.last_login_at) : "Never"}</td>
                          <td className="py-3 pr-4">
                            <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={u.is_org_admin} disabled={isMe} onChange={(e) => void toggle(u.id, { is_org_admin: e.target.checked })} aria-label={`Org admin for ${u.name}`} />
                          </td>
                          <td className="py-3">
                            <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={u.is_active} disabled={isMe} onChange={(e) => void toggle(u.id, { is_active: e.target.checked })} aria-label={`Active for ${u.name}`} />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Pending invites</CardTitle>
              <CardDescription>Links that have not been accepted yet.</CardDescription>
            </CardHeader>
            <CardContent>
              {!invites.data?.length ? (
                <p className="text-sm text-fg-muted">No pending invites.</p>
              ) : (
                <ul className="divide-y divide-border">
                  {invites.data.map((inv) => (
                    <li key={inv.id} className="flex items-center gap-3 py-2.5">
                      <Link2 className="size-4 text-fg-subtle" />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium">{inv.email}</div>
                        <div className="text-xs text-fg-subtle">
                          Expires {formatDate(inv.expires_at)}{inv.is_org_admin ? " · org admin" : ""}{inv.team_role ? ` · ${inv.team_role === "team_admin" ? "team admin" : "member"}` : ""}
                        </div>
                      </div>
                      <Button variant="ghost" size="icon" aria-label="Revoke invite" onClick={() => void revoke.mutateAsync(inv.id).then(() => toast("success", "Invite revoked"))}>
                        <Trash2 />
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </>
  );
}
