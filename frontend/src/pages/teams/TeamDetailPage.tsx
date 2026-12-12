import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ArrowLeft, Pencil, Trash2, UserMinus, UserPlus } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import {
  useAddMember,
  useDeleteTeam,
  useRemoveMember,
  useTeam,
  useTeamMembers,
  useUpdateMember,
  useUpdateTeam,
  useUsers,
} from "@/lib/queries";
import type { TeamRole } from "@/lib/types";
import { formatDate } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { Avatar } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Field, Input, Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

function roleLabel(role: TeamRole) {
  return role === "team_admin" ? "Team admin" : "Member";
}

export function TeamDetailPage() {
  const { teamId = "" } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const me = useAuth((s) => s.user)!;
  const team = useTeam(teamId);
  const members = useTeamMembers(teamId);
  const users = useUsers();
  const updateTeam = useUpdateTeam(teamId);
  const deleteTeam = useDeleteTeam();
  const addMember = useAddMember(teamId);
  const updateMember = useUpdateMember(teamId);
  const removeMember = useRemoveMember(teamId);

  const [editOpen, setEditOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [editForm, setEditForm] = useState({ name: "", description: "" });
  const [addForm, setAddForm] = useState<{ user_id: string; role: TeamRole }>({ user_id: "", role: "member" });
  const [error, setError] = useState<string | null>(null);

  if (team.isLoading || members.isLoading) return <PageLoader />;
  if (team.isError || !team.data) {
    return <EmptyState title="Team not found" description="It may have been deleted, or you are not a member." action={<Button asChild variant="outline"><Link to="/teams">All teams</Link></Button>} />;
  }

  const canManage = me.is_org_admin || team.data.my_role === "team_admin";
  const memberIds = new Set((members.data ?? []).map((m) => m.user_id));
  const addable = (users.data ?? []).filter((u) => u.is_active && !memberIds.has(u.id));

  const openEdit = () => {
    setEditForm({ name: team.data!.name, description: team.data!.description ?? "" });
    setError(null);
    setEditOpen(true);
  };

  const submitEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await updateTeam.mutateAsync({ name: editForm.name, description: editForm.description });
      toast("success", "Team updated");
      setEditOpen(false);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update team");
    }
  };

  const submitAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await addMember.mutateAsync(addForm);
      toast("success", "Member added");
      setAddOpen(false);
      setAddForm({ user_id: "", role: "member" });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not add member");
    }
  };

  const changeRole = async (userId: string, role: TeamRole) => {
    try {
      await updateMember.mutateAsync({ userId, role });
      toast("success", "Role updated");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not update role");
    }
  };

  const remove = async (userId: string, name: string) => {
    if (!window.confirm(`Remove ${name} from ${team.data!.name}?`)) return;
    try {
      await removeMember.mutateAsync(userId);
      toast("success", `${name} removed`);
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not remove member");
    }
  };

  const doDelete = async () => {
    try {
      await deleteTeam.mutateAsync(teamId);
      toast("success", "Team deleted");
      navigate("/teams");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not delete team");
    }
  };

  return (
    <>
      <Link to="/teams" className="mb-3 inline-flex items-center gap-1 text-sm text-fg-muted hover:text-fg">
        <ArrowLeft className="size-4" /> All teams
      </Link>
      <PageHeader
        title={team.data.name}
        description={team.data.description || `Created ${formatDate(team.data.created_at, { timeStyle: undefined })}`}
        actions={
          canManage ? (
            <>
              <Button variant="outline" onClick={openEdit}>
                <Pencil /> Edit
              </Button>
              {me.is_org_admin ? (
                <Button variant="ghost" className="text-danger hover:text-danger" onClick={() => setConfirmDelete(true)}>
                  <Trash2 /> Delete
                </Button>
              ) : null}
            </>
          ) : undefined
        }
      />

      <Card>
        <CardHeader className="flex-row items-center justify-between">
          <div>
            <CardTitle>Members</CardTitle>
            <CardDescription>
              {members.data?.length ?? 0} member{members.data?.length === 1 ? "" : "s"}
            </CardDescription>
          </div>
          {canManage ? (
            <Button size="sm" onClick={() => { setError(null); setAddOpen(true); }} disabled={addable.length === 0}>
              <UserPlus /> Add member
            </Button>
          ) : null}
        </CardHeader>
        <CardContent>
          <ul className="divide-y divide-border">
            {(members.data ?? []).map((m) => (
              <li key={m.user_id} className="flex items-center gap-3 py-3">
                <Avatar name={m.name} />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium">
                    {m.name} {m.user_id === me.id ? <span className="text-fg-subtle">(you)</span> : null}
                  </div>
                  <div className="truncate text-xs text-fg-subtle">{m.email}</div>
                </div>
                {canManage ? (
                  <Select value={m.role} onChange={(e) => void changeRole(m.user_id, e.target.value as TeamRole)} className="w-36" aria-label={`Role for ${m.name}`}>
                    <option value="member">Member</option>
                    <option value="team_admin">Team admin</option>
                  </Select>
                ) : (
                  <Badge variant={m.role === "team_admin" ? "primary" : "default"}>{roleLabel(m.role)}</Badge>
                )}
                {canManage ? (
                  <Button variant="ghost" size="icon" aria-label={`Remove ${m.name}`} onClick={() => void remove(m.user_id, m.name)}>
                    <UserMinus />
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <Dialog open={editOpen} onOpenChange={setEditOpen}>
        <DialogContent title="Edit team">
          <form onSubmit={submitEdit} className="space-y-4">
            <Field label="Name" htmlFor="edit-name" error={error}>
              <Input id="edit-name" required value={editForm.name} onChange={(e) => setEditForm((f) => ({ ...f, name: e.target.value }))} />
            </Field>
            <Field label="Description" htmlFor="edit-desc">
              <Textarea id="edit-desc" rows={2} value={editForm.description} onChange={(e) => setEditForm((f) => ({ ...f, description: e.target.value }))} />
            </Field>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setEditOpen(false)}>Cancel</Button>
              <Button type="submit" loading={updateTeam.isPending}>Save</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={addOpen} onOpenChange={setAddOpen}>
        <DialogContent title="Add a member" description="Only existing people can be added here. Invite new people from People & invites.">
          <form onSubmit={submitAdd} className="space-y-4">
            <Field label="Person" htmlFor="add-user" error={error}>
              <Select id="add-user" required value={addForm.user_id} onChange={(e) => setAddForm((f) => ({ ...f, user_id: e.target.value }))}>
                <option value="" disabled>Select a person</option>
                {addable.map((u) => (
                  <option key={u.id} value={u.id}>{u.name} ({u.email})</option>
                ))}
              </Select>
            </Field>
            <Field label="Role" htmlFor="add-role">
              <Select id="add-role" value={addForm.role} onChange={(e) => setAddForm((f) => ({ ...f, role: e.target.value as TeamRole }))}>
                <option value="member">Member</option>
                <option value="team_admin">Team admin</option>
              </Select>
            </Field>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setAddOpen(false)}>Cancel</Button>
              <Button type="submit" loading={addMember.isPending}>Add</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={confirmDelete} onOpenChange={setConfirmDelete}>
        <DialogContent title={`Delete ${team.data.name}?`} description="Members keep their accounts. This cannot be undone.">
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>Cancel</Button>
            <Button variant="danger" loading={deleteTeam.isPending} onClick={() => void doDelete()}>Delete team</Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
