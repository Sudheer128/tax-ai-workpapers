"use client";
import type { Funnel, Kpi } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { kpiValue, normaliseKpis } from "@/components/app-bits";
import { AutoResult } from "@/components/auto-table";
import { Card, ErrorBox, Loading, Table, td, humanize } from "@/components/ui";

/** Product analytics funnel (F-064) and KPIs. Events are privacy-safe: no document content or identifiers. */
export default function Analytics() {
  const funnel = useQuery<Funnel>(() => api.platform.funnel(), []);
  const kpis = useQuery<Kpi[] | Record<string, unknown>>(() => api.platform.kpis(), []);
  const steps = funnel.data?.steps ?? [];
  const max = Math.max(1, ...steps.map((s) => s.count));
  return (
    <>
      <Card title="Funnel: sample → upload → review → export → return">
        {funnel.loading ? <Loading /> : funnel.error ? <ErrorBox error={funnel.error} /> : steps.length === 0 ? (funnel.data ? <AutoResult data={funnel.data} /> : null) : (
          <ol className="space-y-2" aria-label="Funnel steps">
            {steps.map((s, i) => {
              const conv = i > 0 && steps[i - 1].count ? Math.round((s.count / steps[i - 1].count) * 100) : null;
              return (
                <li key={s.event} className="grid grid-cols-[160px_1fr_auto] items-center gap-3 text-sm">
                  <span className="truncate">{humanize(s.event)}</span>
                  <span className="h-5 rounded bg-slate-100" aria-hidden="true"><span className="block h-5 rounded bg-brand" style={{ width: `${(s.count / max) * 100}%` }} /></span>
                  <span className="num w-28 text-right">{s.count}{conv !== null && <span className="text-xs text-slate-600"> · {conv}%</span>}</span>
                </li>
              );
            })}
          </ol>
        )}
      </Card>
      <Card title="KPIs & targets">
        {kpis.loading ? <Loading /> : kpis.error ? <ErrorBox error={kpis.error} /> : (
          <Table head={["KPI", "Actual", "Target"]} caption="KPIs">
            {normaliseKpis(kpis.data).map((k) => <tr key={k.key ?? k.name}><td className={td}>{k.name}</td><td className={`${td} num font-medium`}>{kpiValue(k)}</td><td className={td}>{k.target ?? "—"}</td></tr>)}
          </Table>
        )}
        <p className="mt-2 text-xs text-slate-600">Targets are initial hypotheses; actuals are measured from privacy-safe events. Visitors can opt out from the site footer, and Do Not Track is honoured.</p>
      </Card>
    </>
  );
}
