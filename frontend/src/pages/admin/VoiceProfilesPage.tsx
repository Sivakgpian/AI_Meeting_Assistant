import { useState } from "react";
import { AudioLines, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { type AdminVoiceProfile, useDeleteVoiceProfile, useVoiceProfiles } from "@/lib/voiceProfiles";
import { PageHeader } from "@/app/shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { useToast } from "@/components/ui/toast";

function statusBadge(p: AdminVoiceProfile) {
  if (p.status !== "active") return <Badge variant="danger">Revoked</Badge>;
  if (!p.consent_current) return <Badge variant="warning">Consent outdated</Badge>;
  if (p.sample_count === 0) return <Badge variant="warning">No sample</Badge>;
  return <Badge variant="success">Active</Badge>;
}

export function VoiceProfilesPage() {
  const profiles = useVoiceProfiles();
  const remove = useDeleteVoiceProfile();
  const toast = useToast();
  const [target, setTarget] = useState<AdminVoiceProfile | null>(null);

  return (
    <>
      <PageHeader
        title="Voice profiles"
        description="People who consented to voice identification. Voiceprints are never shown; only the person can create or add to their own profile."
      />
      {profiles.isLoading ? (
        <PageLoader />
      ) : (profiles.data ?? []).length === 0 ? (
        <EmptyState
          icon={AudioLines}
          title="No voice profiles"
          description="People can opt in from their Settings page. Until someone does, speakers stay anonymous until named."
        />
      ) : (
        <Card>
          <CardContent className="overflow-x-auto p-0">
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase tracking-wide text-fg-subtle">
                <tr className="border-b border-border">
                  <th className="px-5 py-2.5 font-medium">Person</th>
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-3 py-2.5 font-medium">Samples</th>
                  <th className="px-3 py-2.5 font-medium">Consent</th>
                  <th className="px-3 py-2.5 font-medium">Retention until</th>
                  <th className="px-5 py-2.5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {(profiles.data ?? []).map((p) => (
                  <tr key={p.id} className="align-top">
                    <td className="px-5 py-3">
                      <div className="font-medium">
                        {p.user_name} {!p.user_active ? <Badge className="ml-1">Inactive</Badge> : null}
                      </div>
                      <div className="text-xs text-fg-muted">{p.user_email}</div>
                    </td>
                    <td className="px-3 py-3">{statusBadge(p)}</td>
                    <td className="px-3 py-3">
                      <div className="font-medium">{p.sample_count}</div>
                      <div className="text-xs text-fg-muted">
                        {p.enrollment_samples} recorded, {p.confirmed_samples} from meetings
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      <div>{p.consent_given_at ? formatDate(p.consent_given_at) : "-"}</div>
                      <div className="font-mono text-xs text-fg-subtle">{p.consent_version ?? ""}</div>
                    </td>
                    <td className="px-3 py-3">
                      {p.retention_until ? formatDate(p.retention_until, { timeStyle: undefined }) : "-"}
                    </td>
                    <td className="px-5 py-3 text-right">
                      <Button variant="ghost" size="sm" className="text-danger" onClick={() => setTarget(p)}>
                        <Trash2 /> Delete
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}

      <Dialog open={target !== null} onOpenChange={(open) => !open && setTarget(null)}>
        <DialogContent
          title={`Delete ${target?.user_name ?? ""}'s voice profile?`}
          description="All of their voiceprints are deleted immediately and the deletion is recorded in the audit log. They can opt in again later themselves."
        >
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setTarget(null)}>Cancel</Button>
            <Button
              variant="danger"
              loading={remove.isPending}
              onClick={() => {
                if (!target) return;
                void remove
                  .mutateAsync(target.id)
                  .then(() => {
                    toast("success", "Voice profile deleted");
                    setTarget(null);
                  })
                  .catch((err: unknown) =>
                    toast("error", "Could not delete", err instanceof ApiError ? err.message : "Try again."),
                  );
              }}
            >
              <Trash2 /> Delete
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
