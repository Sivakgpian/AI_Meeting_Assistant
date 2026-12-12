import { useState } from "react";
import { useAudit, useUsers } from "@/lib/queries";
import { formatDate } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { PageLoader } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";

const PAGE = 50;

function variantFor(action: string): "default" | "success" | "danger" | "info" | "warning" {
  if (action.endsWith("failed") || action.includes("deleted") || action.includes("revoked")) return "danger";
  if (action.startsWith("auth.")) return "info";
  if (action.includes("created") || action.includes("accepted")) return "success";
  return "default";
}

export function AuditPage() {
  const [offset, setOffset] = useState(0);
  const [filter, setFilter] = useState("");
  const audit = useAudit({ limit: PAGE, offset, action: filter || undefined });
  const users = useUsers();
  const nameOf = (id: string | null) => (id ? (users.data?.find((u) => u.id === id)?.name ?? id.slice(0, 8)) : "system");

  return (
    <>
      <PageHeader title="Audit log" description="Security-relevant actions across the organization." />
      <div className="mb-4 flex items-center gap-2">
        <Input
          placeholder="Filter by action prefix, e.g. auth. or team."
          value={filter}
          onChange={(e) => { setFilter(e.target.value); setOffset(0); }}
          className="max-w-sm font-mono text-xs"
        />
        <span className="text-xs text-fg-subtle">{audit.data ? `${audit.data.total} events` : ""}</span>
      </div>
      <Card>
        <CardContent className="p-0">
          {audit.isLoading ? (
            <PageLoader />
          ) : (
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase tracking-wide text-fg-subtle">
                <tr className="border-b border-border">
                  <th className="px-5 py-2.5 font-medium">When</th>
                  <th className="px-3 py-2.5 font-medium">Action</th>
                  <th className="px-3 py-2.5 font-medium">Actor</th>
                  <th className="px-3 py-2.5 font-medium">Target</th>
                  <th className="px-3 py-2.5 font-medium">Details</th>
                  <th className="px-5 py-2.5 font-medium">IP</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {(audit.data?.items ?? []).map((row) => (
                  <tr key={row.id} className="align-top">
                    <td className="whitespace-nowrap px-5 py-2.5 text-fg-muted">{formatDate(row.created_at)}</td>
                    <td className="px-3 py-2.5"><Badge variant={variantFor(row.action)} className="font-mono">{row.action}</Badge></td>
                    <td className="px-3 py-2.5">{nameOf(row.actor_user_id)}</td>
                    <td className="px-3 py-2.5 text-fg-muted">{row.target_type ? `${row.target_type} ${row.target_id?.slice(0, 8) ?? ""}` : ""}</td>
                    <td className="px-3 py-2.5 font-mono text-xs text-fg-muted">{Object.keys(row.meta).length ? JSON.stringify(row.meta) : ""}</td>
                    <td className="px-5 py-2.5 font-mono text-xs text-fg-subtle">{row.ip ?? ""}</td>
                  </tr>
                ))}
                {audit.data && audit.data.items.length === 0 ? (
                  <tr><td colSpan={6} className="px-5 py-8 text-center text-fg-muted">No events match.</td></tr>
                ) : null}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
      <div className="mt-4 flex items-center justify-between text-sm text-fg-muted">
        <span>
          {audit.data ? `${Math.min(offset + 1, audit.data.total)}–${Math.min(offset + PAGE, audit.data.total)} of ${audit.data.total}` : ""}
        </span>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
          <Button variant="outline" size="sm" disabled={!audit.data || offset + PAGE >= audit.data.total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
        </div>
      </div>
    </>
  );
}
