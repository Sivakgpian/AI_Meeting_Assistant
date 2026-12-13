import { Cpu, RefreshCw } from "lucide-react";
import { useWorkerSystem } from "@/lib/queries";
import { PageHeader } from "@/app/shell";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, PageLoader } from "@/components/ui/empty";

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-1 py-2.5 sm:grid-cols-[11rem_1fr] sm:gap-4">
      <dt className="text-sm text-fg-muted">{label}</dt>
      <dd className="min-w-0 text-sm">{children}</dd>
    </div>
  );
}

function Configured({ ok, reason }: { ok: boolean; reason: string }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Badge variant={ok ? "success" : "warning"}>{ok ? "Configured" : "Not configured"}</Badge>
      {reason ? <span className="text-xs text-fg-muted">{reason}</span> : null}
    </div>
  );
}

function gpuLine(gpu: Record<string, unknown>) {
  const name = typeof gpu.name === "string" ? gpu.name : null;
  const mem = typeof gpu.total_mem_gb === "number" ? `${gpu.total_mem_gb} GB` : typeof gpu.memory_gb === "number" ? `${gpu.memory_gb} GB` : null;
  const available = typeof gpu.available === "boolean" ? gpu.available : typeof gpu.cuda_available === "boolean" ? gpu.cuda_available : null;
  if (name) return `${name}${mem ? ` · ${mem}` : ""}`;
  if (available === false) return "No GPU detected";
  return null;
}

export function SystemPage() {
  const system = useWorkerSystem(true);
  const s = system.data;
  return (
    <>
      <PageHeader
        title="System"
        description="What the worker runs on and which models are configured."
        actions={
          <Button variant="outline" size="sm" onClick={() => void system.refetch()} loading={system.isFetching}>
            <RefreshCw /> Refresh
          </Button>
        }
      />
      {system.isLoading ? (
        <PageLoader />
      ) : !s ? (
        <EmptyState icon={Cpu} title="System information unavailable" description="The API could not report the worker configuration." />
      ) : (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2"><Cpu className="size-4 text-fg-muted" /> Processing</CardTitle>
              <CardDescription>Device and queue, refreshed every 15 seconds.</CardDescription>
            </CardHeader>
            <CardContent>
              <dl className="divide-y divide-border">
                <Row label="Device">
                  <span className="font-mono text-xs">{s.device}</span>
                  {s.device_reason ? <div className="mt-0.5 text-xs text-fg-muted">{s.device_reason}</div> : null}
                </Row>
                <Row label="GPU">
                  {gpuLine(s.gpu) ?? <span className="text-fg-muted">Unknown</span>}
                  {Object.keys(s.gpu).length ? (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-xs text-fg-subtle hover:text-fg">Details</summary>
                      <pre className="mt-1 overflow-x-auto rounded-md bg-bg-subtle p-2 font-mono text-[11px] leading-5 text-fg-muted">{JSON.stringify(s.gpu, null, 2)}</pre>
                    </details>
                  ) : null}
                </Row>
                <Row label="Queue">
                  <span className="tabular-nums">{s.queue_depth} waiting · {s.running} running</span>
                </Row>
                {s.source ? <Row label="Reported by"><span className="text-fg-muted">{s.source}</span></Row> : null}
              </dl>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Models</CardTitle>
              <CardDescription>Transcription, speaker separation and the language model behind meeting notes and Ask.</CardDescription>
            </CardHeader>
            <CardContent>
              <dl className="divide-y divide-border">
                <Row label="Transcription">
                  <span className="font-medium">{s.asr_backend}</span>
                  {s.asr_model ? <span className="text-fg-muted"> · {s.asr_model}</span> : null}
                </Row>
                <Row label="Speaker separation">
                  <div className="font-medium">{s.diarization_backend || <span className="text-fg-muted">—</span>}</div>
                  <div className="mt-1"><Configured ok={s.diarization_configured} reason={s.diarization_reason} /></div>
                </Row>
                <Row label="Language model">
                  <div className="font-medium">
                    {s.llm_provider || <span className="text-fg-muted">—</span>}
                    {s.llm_model ? <span className="text-fg-muted"> · {s.llm_model}</span> : null}
                  </div>
                  <div className="mt-1"><Configured ok={s.llm_configured} reason={s.llm_reason} /></div>
                  {!s.llm_configured ? <p className="mt-1 text-xs text-fg-subtle">Meeting notes, action items and Ask need a configured language model.</p> : null}
                </Row>
              </dl>
            </CardContent>
          </Card>
        </div>
      )}
    </>
  );
}
