import { useState } from "react";
import { Check, Copy, KeyRound, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import { type ApiKeyCreated, type ApiKeyScope, useApiKeys, useCreateApiKey, useRevokeApiKey } from "@/lib/enterprise";
import { formatDate, relativeTime } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

export function CopyButton({ value, label = "Copy" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      onClick={() => {
        void navigator.clipboard.writeText(value).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        });
      }}
    >
      {copied ? <Check /> : <Copy />} {copied ? "Copied" : label}
    </Button>
  );
}

function NewKeyDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const create = useCreateApiKey();
  const [name, setName] = useState("");
  const [scope, setScope] = useState<ApiKeyScope>("read");
  const [expiry, setExpiry] = useState("90");
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  const [error, setError] = useState<string | null>(null);

  const close = (next: boolean) => {
    if (!next) {
      setCreated(null);
      setName("");
      setScope("read");
      setExpiry("90");
      setError(null);
    }
    onOpenChange(next);
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const key = await create.mutateAsync({
        name: name.trim(),
        scope,
        expires_in_days: expiry === "never" ? null : Number(expiry),
      });
      setCreated(key);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the key");
    }
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent
        title={created ? "Copy your new API key" : "New API key"}
        description={
          created
            ? "This is the only time the key is shown. Store it in a secret manager."
            : "Keys act with your permissions. Read keys can only fetch data."
        }
      >
        {created ? (
          <div className="space-y-4">
            <div className="break-all rounded-md border border-border bg-bg-subtle p-3 font-mono text-xs">{created.key}</div>
            <p className="text-xs text-fg-muted">
              Use it as <span className="font-mono">Authorization: Bearer &lt;key&gt;</span> on <span className="font-mono">/api/v1</span>.
            </p>
            <div className="flex justify-end gap-2">
              <CopyButton value={created.key} label="Copy key" />
              <Button onClick={() => close(false)}>Done</Button>
            </div>
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-4">
            <Field label="Name" htmlFor="key-name" hint="What uses this key, e.g. “Reporting script”.">
              <Input id="key-name" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} autoFocus />
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Access" htmlFor="key-scope">
                <Select id="key-scope" value={scope} onChange={(e) => setScope(e.target.value as ApiKeyScope)}>
                  <option value="read">Read only</option>
                  <option value="write">Read and write</option>
                </Select>
              </Field>
              <Field label="Expires" htmlFor="key-expiry">
                <Select id="key-expiry" value={expiry} onChange={(e) => setExpiry(e.target.value)}>
                  <option value="30">In 30 days</option>
                  <option value="90">In 90 days</option>
                  <option value="365">In 1 year</option>
                  <option value="never">Never</option>
                </Select>
              </Field>
            </div>
            {error ? <p className="text-sm text-danger">{error}</p> : null}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => close(false)}>Cancel</Button>
              <Button type="submit" loading={create.isPending} disabled={!name.trim()}>Create key</Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function ApiKeysCard() {
  const keys = useApiKeys();
  const revoke = useRevokeApiKey();
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [confirm, setConfirm] = useState<string | null>(null);
  const items = keys.data ?? [];

  const doRevoke = async (id: string) => {
    try {
      await revoke.mutateAsync(id);
      toast("success", "API key revoked");
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not revoke the key");
    } finally {
      setConfirm(null);
    }
  };

  return (
    <Card className="lg:col-span-2">
      <CardHeader className="flex-row items-start justify-between gap-4">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2"><KeyRound className="size-4 text-fg-muted" /> API keys</CardTitle>
          <CardDescription>Personal keys for scripts and integrations. They can do what you can do in MeetMind.</CardDescription>
        </div>
        <Button size="sm" onClick={() => setOpen(true)}>New key</Button>
      </CardHeader>
      <CardContent>
        {keys.isLoading ? (
          <p className="text-sm text-fg-muted">Loading…</p>
        ) : items.length === 0 ? (
          <p className="text-sm text-fg-muted">No API keys yet.</p>
        ) : (
          <ul className="divide-y divide-border">
            {items.map((k) => (
              <li key={k.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-3">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">{k.name}</span>
                    <span className="font-mono text-xs text-fg-subtle">mm_{k.prefix}_…</span>
                    <Badge variant={k.scope === "write" ? "warning" : "info"}>{k.scope === "write" ? "Read & write" : "Read only"}</Badge>
                    {!k.active ? <Badge variant="danger">{k.revoked_at ? "Revoked" : "Expired"}</Badge> : null}
                  </div>
                  <div className="mt-0.5 text-xs text-fg-muted">
                    Created {formatDate(k.created_at, { timeStyle: undefined })}
                    {" · "}
                    {k.last_used_at ? `last used ${relativeTime(k.last_used_at)}` : "never used"}
                    {" · "}
                    {k.expires_at ? `expires ${formatDate(k.expires_at, { timeStyle: undefined })}` : "no expiry"}
                  </div>
                </div>
                {k.active ? (
                  confirm === k.id ? (
                    <div className="flex items-center gap-2">
                      <span className="text-xs text-fg-muted">Revoke now?</span>
                      <Button size="sm" variant="danger" loading={revoke.isPending} onClick={() => void doRevoke(k.id)}>Revoke</Button>
                      <Button size="sm" variant="ghost" onClick={() => setConfirm(null)}>Cancel</Button>
                    </div>
                  ) : (
                    <Button size="sm" variant="ghost" onClick={() => setConfirm(k.id)} aria-label={`Revoke ${k.name}`}>
                      <Trash2 /> Revoke
                    </Button>
                  )
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
      <NewKeyDialog open={open} onOpenChange={setOpen} />
    </Card>
  );
}
