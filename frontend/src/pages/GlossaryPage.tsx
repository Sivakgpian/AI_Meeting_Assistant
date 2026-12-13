import { useMemo, useState } from "react";
import { BookA, FileUp, Pencil, Plus, Search, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api";
import {
  parseAliases,
  useCreateTerm,
  useDeleteTerm,
  useGlossary,
  useImportTerms,
  useUpdateTerm,
  type GlossaryImportResult,
  type GlossaryTerm,
} from "@/lib/glossary";
import { useTeams } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Field, Input, Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";

const ORG = "__org__";

type Scope = typeof ORG | string;

function ScopeChip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors focus-visible:ring-2 focus-visible:ring-ring/40",
        active ? "border-transparent bg-primary text-primary-fg" : "border-border-strong bg-bg-elevated text-fg-muted hover:bg-bg-subtle hover:text-fg",
      )}
    >
      {children}
    </button>
  );
}

interface TermForm {
  term: string;
  aliases: string;
  case_sensitive: boolean;
  scope: Scope;
}

export function GlossaryPage() {
  const toast = useToast();
  const glossary = useGlossary();
  const teams = useTeams();
  const createTerm = useCreateTerm();
  const updateTerm = useUpdateTerm();
  const deleteTerm = useDeleteTerm();
  const importTerms = useImportTerms();

  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | Scope>("all");
  const [editing, setEditing] = useState<GlossaryTerm | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [form, setForm] = useState<TermForm>({ term: "", aliases: "", case_sensitive: false, scope: ORG });
  const [formError, setFormError] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState("");
  const [importScope, setImportScope] = useState<Scope>(ORG);
  const [importResult, setImportResult] = useState<GlossaryImportResult | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<GlossaryTerm | null>(null);

  const teamName = useMemo(() => new Map((teams.data ?? []).map((t) => [t.id, t.name])), [teams.data]);
  const data = glossary.data;
  const scopes: { value: Scope; label: string }[] = useMemo(() => {
    if (!data) return [];
    const out: { value: Scope; label: string }[] = [];
    if (data.can_edit_org) out.push({ value: ORG, label: "Whole organisation" });
    for (const id of data.editable_team_ids) out.push({ value: id, label: teamName.get(id) ?? "Team" });
    return out;
  }, [data, teamName]);
  const canAdd = scopes.length > 0;

  const filterChips = useMemo(() => {
    const ids = new Set((data?.items ?? []).map((t) => t.team_id).filter((id): id is string => Boolean(id)));
    return [...ids].map((id) => ({ id, name: teamName.get(id) ?? data?.items.find((t) => t.team_id === id)?.team_name ?? "Team" }));
  }, [data, teamName]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (data?.items ?? []).filter((t) => {
      if (filter === ORG && t.team_id !== null) return false;
      if (filter !== "all" && filter !== ORG && t.team_id !== filter) return false;
      if (!q) return true;
      return t.term.toLowerCase().includes(q) || t.aliases.some((a) => a.toLowerCase().includes(q));
    });
  }, [data, filter, query]);

  if (glossary.isLoading) return <PageLoader />;
  if (glossary.isError || !data) {
    return <EmptyState title="Could not load the glossary" description="Try again in a moment." />;
  }

  const openCreate = () => {
    setEditing(null);
    setForm({ term: "", aliases: "", case_sensitive: false, scope: scopes[0]?.value ?? ORG });
    setFormError(null);
    setFormOpen(true);
  };

  const openEdit = (t: GlossaryTerm) => {
    setEditing(t);
    setForm({ term: t.term, aliases: t.aliases.join("\n"), case_sensitive: t.case_sensitive, scope: t.team_id ?? ORG });
    setFormError(null);
    setFormOpen(true);
  };

  const submitForm = async (e: React.FormEvent) => {
    e.preventDefault();
    const aliases = parseAliases(form.aliases);
    try {
      if (editing) {
        await updateTerm.mutateAsync({ id: editing.id, term: form.term, aliases, case_sensitive: form.case_sensitive });
        toast("success", "Term updated");
      } else {
        await createTerm.mutateAsync({
          term: form.term,
          aliases,
          case_sensitive: form.case_sensitive,
          team_id: form.scope === ORG ? null : form.scope,
        });
        toast("success", `"${form.term.trim()}" added`);
      }
      setFormOpen(false);
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Could not save the term");
    }
  };

  const doDelete = async () => {
    if (!confirmDelete) return;
    try {
      await deleteTerm.mutateAsync(confirmDelete.id);
      toast("success", `"${confirmDelete.term}" removed`);
      setConfirmDelete(null);
    } catch (err) {
      toast("error", err instanceof ApiError ? err.message : "Could not delete the term");
    }
  };

  const openImport = () => {
    setImportText("");
    setImportScope(scopes[0]?.value ?? ORG);
    setImportResult(null);
    setImportError(null);
    setImportOpen(true);
  };

  const readFile = async (file: File | undefined) => {
    if (!file) return;
    setImportText(await file.text());
  };

  const submitImport = async (e: React.FormEvent) => {
    e.preventDefault();
    setImportError(null);
    try {
      const result = await importTerms.mutateAsync({ csv: importText, team_id: importScope === ORG ? null : importScope });
      setImportResult(result);
      toast("success", `Imported: ${result.created} added, ${result.updated} updated`);
    } catch (err) {
      setImportError(err instanceof ApiError ? err.message : "Import failed");
    }
  };

  return (
    <>
      <PageHeader
        title="Glossary"
        description="Product names, acronyms and jargon the transcripts should spell correctly. Add known misrecognitions as aliases; new meetings get a corrected transcript version, the verbatim one stays in the version history."
        actions={
          canAdd ? (
            <>
              <Button variant="outline" onClick={openImport}>
                <FileUp /> Import CSV
              </Button>
              <Button onClick={openCreate}>
                <Plus /> Add term
              </Button>
            </>
          ) : undefined
        }
      />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-fg-subtle" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search terms and aliases" className="pl-8" aria-label="Search glossary" />
        </div>
        <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Scope filter">
          <ScopeChip active={filter === "all"} onClick={() => setFilter("all")}>All</ScopeChip>
          <ScopeChip active={filter === ORG} onClick={() => setFilter(ORG)}>Organisation</ScopeChip>
          {filterChips.map((t) => (
            <ScopeChip key={t.id} active={filter === t.id} onClick={() => setFilter(t.id)}>{t.name}</ScopeChip>
          ))}
        </div>
        <span className="ml-auto text-xs text-fg-subtle">{`${visible.length} of ${data.items.length} term${data.items.length === 1 ? "" : "s"}`}</span>
      </div>

      {data.items.length === 0 ? (
        <EmptyState
          icon={BookA}
          title="No glossary terms yet"
          description={canAdd ? "Add the words your recordings get wrong, for example product names, customer names or internal acronyms." : "Ask a team admin or an org admin to add terms."}
          action={canAdd ? <Button onClick={openCreate}><Plus /> Add the first term</Button> : undefined}
        />
      ) : visible.length === 0 ? (
        <EmptyState icon={Search} title="No terms match" description="Change the search or the scope filter." />
      ) : (
        <Card>
          <CardContent className="overflow-x-auto p-0">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border text-left text-xs uppercase tracking-wide text-fg-subtle">
                  <th className="px-5 py-2.5 font-medium">Term</th>
                  <th className="px-3 py-2.5 font-medium">Known misrecognitions</th>
                  <th className="px-3 py-2.5 font-medium">Scope</th>
                  <th className="w-24 px-5 py-2.5"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {visible.map((t) => (
                  <tr key={t.id} className="align-top">
                    <td className="px-5 py-3">
                      <div className="flex items-center gap-2 font-medium">
                        {t.term}
                        {t.case_sensitive ? <Badge variant="outline" title="Matched with exact case only">Aa</Badge> : null}
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      {t.aliases.length ? (
                        <div className="flex flex-wrap gap-1">
                          {t.aliases.map((a) => <Badge key={a}>{a}</Badge>)}
                        </div>
                      ) : (
                        <span className="text-fg-subtle">Fuzzy matching only</span>
                      )}
                    </td>
                    <td className="px-3 py-3 whitespace-nowrap">
                      {t.team_id ? <Badge variant="info">{t.team_name ?? teamName.get(t.team_id) ?? "Team"}</Badge> : <Badge variant="primary">Organisation</Badge>}
                    </td>
                    <td className="px-5 py-2 text-right whitespace-nowrap">
                      {t.can_edit ? (
                        <>
                          <Button variant="ghost" size="icon" aria-label={`Edit ${t.term}`} onClick={() => openEdit(t)}><Pencil /></Button>
                          <Button variant="ghost" size="icon" aria-label={`Delete ${t.term}`} onClick={() => setConfirmDelete(t)}><Trash2 /></Button>
                        </>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}

      <p className="mt-4 text-xs text-fg-subtle">
        Corrections run after speaker labelling on every new or reprocessed meeting. To apply glossary changes to an existing meeting, open it and choose "Apply glossary again" in its menu. Exact aliases are always replaced; other spellings are corrected only when they are very close to the term (case and spacing ignored). Manually edited transcripts are never changed.
      </p>

      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent title={editing ? `Edit "${editing.term}"` : "Add a glossary term"} description="The term is written exactly as it should appear in transcripts.">
          <form onSubmit={submitForm} className="space-y-4">
            <Field label="Term" htmlFor="g-term" error={formError}>
              <Input id="g-term" required maxLength={200} value={form.term} onChange={(e) => setForm((f) => ({ ...f, term: e.target.value }))} placeholder="Kubernetes" autoFocus />
            </Field>
            <Field label="Known misrecognitions" htmlFor="g-aliases" hint="One per line or comma-separated, e.g. how the recording currently spells it.">
              <Textarea id="g-aliases" rows={4} value={form.aliases} onChange={(e) => setForm((f) => ({ ...f, aliases: e.target.value }))} placeholder={"cooper netties\nkuber nettis"} />
            </Field>
            {!editing ? (
              <Field label="Applies to" htmlFor="g-scope">
                <Select id="g-scope" value={form.scope} onChange={(e) => setForm((f) => ({ ...f, scope: e.target.value }))}>
                  {scopes.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                </Select>
              </Field>
            ) : null}
            <label className="flex items-start gap-2 text-sm">
              <input type="checkbox" className="mt-0.5 size-4 accent-[var(--color-primary)]" checked={form.case_sensitive} onChange={(e) => setForm((f) => ({ ...f, case_sensitive: e.target.checked }))} />
              <span>
                Case-sensitive
                <span className="block text-xs text-fg-subtle">Only exact-case matches are corrected and fuzzy matching is off. Use it for short words that are also ordinary English (Go, IT).</span>
              </span>
            </label>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setFormOpen(false)}>Cancel</Button>
              <Button type="submit" loading={createTerm.isPending || updateTerm.isPending}>{editing ? "Save" : "Add term"}</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={importOpen} onOpenChange={setImportOpen}>
        <DialogContent
          title="Import terms from CSV"
          description="Columns: term, aliases (separated by | or ;), case_sensitive (true/false, optional). A header row is optional. Existing terms get the new aliases added."
          className="max-w-2xl"
        >
          <form onSubmit={submitImport} className="space-y-4">
            <Field label="Applies to" htmlFor="g-import-scope">
              <Select id="g-import-scope" value={importScope} onChange={(e) => setImportScope(e.target.value)}>
                {scopes.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
              </Select>
            </Field>
            <Field label="CSV" htmlFor="g-import-text" error={importError}>
              <Textarea
                id="g-import-text"
                rows={8}
                required
                className="font-mono text-xs"
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
                placeholder={"term,aliases,case_sensitive\nKubernetes,cooper netties|kuber nettis,false\nPostgreSQL,post gress|postgres sequel,\nAWS,,true"}
              />
            </Field>
            <div className="flex items-center gap-2 text-sm">
              <label className="cursor-pointer text-primary hover:underline">
                Load a .csv file
                <input type="file" accept=".csv,text/csv,text/plain" className="sr-only" onChange={(e) => void readFile(e.target.files?.[0])} />
              </label>
            </div>
            {importResult ? (
              <div className="rounded-md border border-border bg-bg-subtle p-3 text-sm">
                <div>{`${importResult.created} added, ${importResult.updated} updated, ${importResult.unchanged} unchanged.`}</div>
                {importResult.errors.length ? (
                  <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-danger">
                    {importResult.errors.map((err) => <li key={err}>{err}</li>)}
                  </ul>
                ) : null}
              </div>
            ) : null}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={() => setImportOpen(false)}>{importResult ? "Close" : "Cancel"}</Button>
              <Button type="submit" loading={importTerms.isPending} disabled={!importText.trim()}>Import</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={confirmDelete !== null} onOpenChange={(open) => !open && setConfirmDelete(null)}>
        <DialogContent title={`Remove "${confirmDelete?.term ?? ""}"?`} description="Meetings processed from now on will no longer correct this term. Existing meetings keep their corrected transcript until you choose &quot;Apply glossary again&quot; on the meeting.">
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setConfirmDelete(null)}>Cancel</Button>
            <Button variant="danger" loading={deleteTerm.isPending} onClick={() => void doDelete()}>Remove term</Button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
