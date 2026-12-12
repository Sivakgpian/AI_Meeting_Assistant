import { useState } from "react";
import { Link } from "react-router";
import { Plus, Users } from "lucide-react";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useCreateTeam, useTeams } from "@/lib/queries";
import { PageHeader } from "@/app/shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Field, Input, Textarea } from "@/components/ui/input";
import { useToast } from "@/components/ui/toast";

function CreateTeamDialog() {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState<string | null>(null);
  const create = useCreateTeam();
  const toast = useToast();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const team = await create.mutateAsync({ name, description: description || undefined });
      toast("success", `Team "${team.name}" created`);
      setOpen(false);
      setName("");
      setDescription("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create team");
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> New team
        </Button>
      </DialogTrigger>
      <DialogContent title="Create a team" description="Teams scope who can see which meetings.">
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor="team-name" error={error}>
            <Input id="team-name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="Platform Engineering" autoFocus />
          </Field>
          <Field label="Description" htmlFor="team-desc" hint="Optional">
            <Textarea id="team-desc" value={description} onChange={(e) => setDescription(e.target.value)} rows={2} />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" loading={create.isPending}>
              Create team
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function TeamsPage() {
  const user = useAuth((s) => s.user)!;
  const teams = useTeams();

  return (
    <>
      <PageHeader
        title="Teams"
        description="Every meeting belongs to a team. Team admins manage members; org admins manage everything."
        actions={user.is_org_admin ? <CreateTeamDialog /> : undefined}
      />
      {teams.isLoading ? (
        <PageLoader />
      ) : !teams.data?.length ? (
        <EmptyState
          icon={Users}
          title="No teams yet"
          description={user.is_org_admin ? "Create the first team to start organizing meetings." : "An organization admin needs to create teams first."}
          action={user.is_org_admin ? <CreateTeamDialog /> : undefined}
        />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {teams.data.map((team) => (
            <Link key={team.id} to={`/teams/${team.id}`} className="group">
              <Card className="h-full transition-colors group-hover:border-border-strong">
                <CardContent className="p-5">
                  <div className="flex items-start justify-between gap-2">
                    <span className="flex size-9 items-center justify-center rounded-md bg-primary-soft text-primary">
                      <Users className="size-4" />
                    </span>
                    {team.my_role ? (
                      <Badge variant={team.my_role === "team_admin" ? "primary" : "default"}>
                        {team.my_role === "team_admin" ? "Team admin" : "Member"}
                      </Badge>
                    ) : (
                      <Badge variant="outline">Not a member</Badge>
                    )}
                  </div>
                  <h3 className="mt-3 font-semibold group-hover:text-primary">{team.name}</h3>
                  <p className="mt-1 line-clamp-2 text-sm text-fg-muted">{team.description || "No description"}</p>
                  <p className="mt-3 text-xs text-fg-subtle">
                    {team.member_count} member{team.member_count === 1 ? "" : "s"}
                  </p>
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>
      )}
    </>
  );
}
