import { useMemo, useState } from "react";
import { BarChart3, RefreshCw } from "lucide-react";
import { formatBytes, formatCount, type Usage, useUsage } from "@/lib/enterprise";
import { formatDuration } from "@/lib/utils";
import { PageHeader } from "@/app/shell";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EmptyState, PageLoader } from "@/components/ui/empty";
import { Select } from "@/components/ui/select";

const RANGES = [
  { value: "3", label: "Last 3 months" },
  { value: "6", label: "Last 6 months" },
  { value: "12", label: "Last 12 months" },
];

function rangeFor(months: number) {
  const to = new Date();
  const from = new Date(Date.UTC(to.getUTCFullYear(), to.getUTCMonth() - (months - 1), 1));
  return { from: from.toISOString(), to: to.toISOString(), months };
}

function monthLabel(month: string) {
  const [y, m] = month.split("-").map(Number);
  return new Intl.DateTimeFormat(undefined, { month: "short", year: "2-digit" }).format(new Date(y, m - 1, 1));
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <div className="text-xs font-medium text-fg-muted">{label}</div>
        <div className="mt-1 text-2xl font-semibold tabular-nums tracking-tight">{value}</div>
        {hint ? <div className="mt-0.5 text-xs text-fg-subtle">{hint}</div> : null}
      </CardContent>
    </Card>
  );
}

/** Vertical bars, one per month (single series, so no legend; the card title names it). */
function MonthlyBars({ data, months }: { data: Usage; months: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const series = useMemo(() => {
    const totals = new Map<string, { hours: number; meetings: number }>();
    for (const row of data.months) {
      const cur = totals.get(row.month) ?? { hours: 0, meetings: 0 };
      totals.set(row.month, { hours: cur.hours + row.audio_hours, meetings: cur.meetings + row.meetings });
    }
    const out: { month: string; hours: number; meetings: number }[] = [];
    const end = new Date(data.to);
    for (let i = months - 1; i >= 0; i--) {
      const d = new Date(Date.UTC(end.getUTCFullYear(), end.getUTCMonth() - i, 1));
      const key = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
      out.push({ month: key, ...(totals.get(key) ?? { hours: 0, meetings: 0 }) });
    }
    return out;
  }, [data, months]);
  const max = Math.max(1, ...series.map((s) => s.hours));
  const W = 640;
  const H = 200;
  const pad = { top: 16, bottom: 28, left: 8, right: 8 };
  const slot = (W - pad.left - pad.right) / series.length;
  const barW = Math.min(48, slot - 8);
  const plotH = H - pad.top - pad.bottom;

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="h-52 w-full" role="img" aria-label="Processed audio hours per month">
        <line x1={pad.left} x2={W - pad.right} y1={H - pad.bottom} y2={H - pad.bottom} stroke="var(--border-strong)" strokeWidth={1} />
        {series.map((s, i) => {
          const h = (s.hours / max) * plotH;
          const x = pad.left + i * slot + (slot - barW) / 2;
          const y = H - pad.bottom - h;
          return (
            <g key={s.month} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              <rect x={pad.left + i * slot} y={pad.top} width={slot} height={plotH} fill="transparent" />
              {h > 0 ? (
                <path
                  d={`M${x},${H - pad.bottom} V${y + Math.min(4, h)} Q${x},${y} ${x + Math.min(4, h)},${y} H${x + barW - Math.min(4, h)} Q${x + barW},${y} ${x + barW},${y + Math.min(4, h)} V${H - pad.bottom} Z`}
                  fill="var(--primary)"
                  opacity={hover === null || hover === i ? 1 : 0.55}
                />
              ) : null}
              <text x={x + barW / 2} y={H - 10} textAnchor="middle" fontSize={11} fill="var(--fg-muted)">
                {monthLabel(s.month)}
              </text>
            </g>
          );
        })}
      </svg>
      {hover !== null ? (
        <div
          className="pointer-events-none absolute top-0 rounded-md border border-border bg-bg-elevated px-2.5 py-1.5 text-xs shadow-md"
          style={{ left: `${((hover + 0.5) / series.length) * 100}%`, transform: "translateX(-50%)" }}
        >
          <div className="font-medium">{monthLabel(series[hover].month)}</div>
          <div className="tabular-nums text-fg-muted">
            {series[hover].hours.toFixed(1)} h · {series[hover].meetings} meeting{series[hover].meetings === 1 ? "" : "s"}
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** Horizontal bars: average seconds per pipeline stage. */
function StageBars({ data }: { data: Usage }) {
  const max = Math.max(1, ...data.stage_timings.map((s) => s.avg_s));
  if (data.stage_timings.length === 0) return <p className="text-sm text-fg-muted">No completed stages in this range.</p>;
  return (
    <ul className="space-y-2.5">
      {data.stage_timings.map((s) => (
        <li key={s.stage} className="grid grid-cols-[6.5rem_1fr_5.5rem] items-center gap-3 text-sm" title={`${s.runs} runs · max ${formatDuration(s.max_s)}`}>
          <span className="truncate font-mono text-xs text-fg-muted">{s.stage}</span>
          <span className="h-2.5 rounded-r-[4px] bg-bg-subtle">
            <span className="block h-full rounded-r-[4px] bg-primary" style={{ width: `${Math.max(1, (s.avg_s / max) * 100)}%` }} />
          </span>
          <span className="text-right tabular-nums">{s.avg_s < 60 ? `${s.avg_s.toFixed(1)} s` : formatDuration(s.avg_s)}</span>
        </li>
      ))}
    </ul>
  );
}

export function UsagePage() {
  const [months, setMonths] = useState("6");
  const range = useMemo(() => rangeFor(Number(months)), [months]);
  const usage = useUsage(range.from, range.to);
  const u = usage.data;
  const totalHours = u ? u.months.reduce((acc, m) => acc + m.audio_hours, 0) : 0;
  const teams = useMemo(() => {
    if (!u) return [];
    const byTeam = new Map<string, { hours: number; meetings: number }>();
    for (const m of u.months) {
      const cur = byTeam.get(m.team_name) ?? { hours: 0, meetings: 0 };
      byTeam.set(m.team_name, { hours: cur.hours + m.audio_hours, meetings: cur.meetings + m.meetings });
    }
    return [...byTeam.entries()].sort((a, b) => b[1].hours - a[1].hours);
  }, [u]);

  return (
    <>
      <PageHeader
        title="Usage"
        description="Processed audio, jobs, model usage and storage for your organization."
        actions={
          <>
            <Select value={months} onChange={(e) => setMonths(e.target.value)} aria-label="Time range" className="w-40">
              {RANGES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
            </Select>
            <Button variant="outline" size="sm" onClick={() => void usage.refetch()} loading={usage.isFetching}>
              <RefreshCw /> Refresh
            </Button>
          </>
        }
      />
      {usage.isLoading ? (
        <PageLoader />
      ) : !u ? (
        <EmptyState icon={BarChart3} title="Usage unavailable" description="The server could not compute usage numbers." />
      ) : (
        <div className="space-y-6">
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Stat label="Audio processed" value={`${totalHours.toFixed(1)} h`} hint={`${teams.reduce((a, [, t]) => a + t.meetings, 0)} meetings`} />
            <Stat label="Jobs" value={formatCount(u.jobs_total)} hint={`${(u.failure_rate * 100).toFixed(1)} % failed`} />
            <Stat label="LLM tokens" value={formatCount(u.llm_tokens_in + u.llm_tokens_out)} hint={`${formatCount(u.llm_tokens_in)} in · ${formatCount(u.llm_tokens_out)} out`} />
            <Stat label="Storage" value={formatBytes(u.storage_bytes)} hint={`Queue: ${u.queue_depth} waiting · ${u.running} running`} />
          </div>
          <div className="grid gap-6 lg:grid-cols-[1.4fr_1fr]">
            <Card>
              <CardHeader>
                <CardTitle>Processed audio hours per month</CardTitle>
                <CardDescription>First successful processing of each meeting; reprocessing is not counted twice.</CardDescription>
              </CardHeader>
              <CardContent><MonthlyBars data={u} months={range.months} /></CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Average time per stage</CardTitle>
                <CardDescription>Completed stage runs in this range. Hover for run count and maximum.</CardDescription>
              </CardHeader>
              <CardContent><StageBars data={u} /></CardContent>
            </Card>
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle>By team</CardTitle></CardHeader>
              <CardContent>
                {teams.length === 0 ? (
                  <p className="text-sm text-fg-muted">No processed meetings in this range.</p>
                ) : (
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="text-left text-xs text-fg-muted">
                        <th className="pb-2 font-medium">Team</th>
                        <th className="pb-2 text-right font-medium">Meetings</th>
                        <th className="pb-2 text-right font-medium">Hours</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {teams.map(([name, t]) => (
                        <tr key={name}>
                          <td className="py-2">{name}</td>
                          <td className="py-2 text-right tabular-nums">{t.meetings}</td>
                          <td className="py-2 text-right tabular-nums">{t.hours.toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Jobs by status</CardTitle></CardHeader>
              <CardContent>
                <table className="w-full text-sm">
                  <tbody className="divide-y divide-border">
                    {Object.entries(u.jobs_by_status).sort().map(([status, n]) => (
                      <tr key={status}>
                        <td className="py-2 capitalize">{status}</td>
                        <td className="py-2 text-right tabular-nums">{n}</td>
                      </tr>
                    ))}
                    <tr>
                      <td className="py-2 text-fg-muted">Meetings created</td>
                      <td className="py-2 text-right tabular-nums">{u.meetings_created}</td>
                    </tr>
                    <tr>
                      <td className="py-2 text-fg-muted">Notes generated</td>
                      <td className="py-2 text-right tabular-nums">{u.llm_runs}</td>
                    </tr>
                  </tbody>
                </table>
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </>
  );
}
