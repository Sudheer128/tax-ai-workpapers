"use client";
import type { Funnel, Kpis } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { kpiList, kpiValue } from "@/components/app-bits";
import { Card, ErrorBox, Loading, Table, td, humanize } from "@/components/ui";

/** Product analytics funnel (F-064) and KPIs. Events are privacy-safe: no document content or identifiers. */
export default function Analytics() {
  const funnel = useQuery<Funnel>(() => api.platform.funnel(), []);
  const kpis = useQuery<Kpis>(() => api.platform.kpis(), []);
  const steps = funnel.data?.steps ?? [];
  const max = Math.max(1, ...steps.map((s) => s.actors));
  return (
    <>
      <Card title={`Funnel: sample → upload → review → export → return${funnel.data ? ` (last ${funnel.data.days} days, ${funnel.data.actors} actors)` : ""}`}>
        {funnel.loading ? <Loading /> : funnel.error ? <ErrorBox error={funnel.error} /> : (
          <ol className="space-y-2" aria-label="Funnel steps">
            {steps.map((s) => (
              <li key={s.step} className="grid grid-cols-[160px_1fr_auto] items-center gap-3 text-sm">
                <span className="truncate">{humanize(s.step)}</span>
                <span className="h-5 rounded bg-slate-100" aria-hidden="true"><span className="block h-5 rounded bg-brand" style={{ width: `${(s.actors / max) * 100}%` }} /></span>
                <span className="num w-28 text-right">{s.actors}{s.conversion_from_previous !== null && <span className="text-xs text-slate-600"> · {s.conversion_from_previous}%</span>}</span>
              </li>
            ))}
          </ol>
        )}
      </Card>
      <Card title="KPIs & targets">
        {kpis.loading ? <Loading /> : kpis.error ? <ErrorBox error={kpis.error} /> : kpis.data && (
          <>
            <Table head={["KPI", "Actual", "Target", "Sample", "Definition"]} caption="KPIs">
              {kpiList(kpis.data).map((k) => <tr key={k.key}><td className={td}>{k.name}</td><td className={`${td} num font-medium`}>{kpiValue(k)}</td><td className={td}>{k.target}</td><td className={`${td} num`}>{k.n}</td><td className={`${td} text-xs text-slate-700`}>{k.definition}</td></tr>)}
            </Table>
            {Object.keys(kpis.data.not_computed).length > 0 && (
              <ul className="mt-2 list-disc pl-5 text-xs text-slate-600">{Object.entries(kpis.data.not_computed).map(([k, why]) => <li key={k}><strong>{humanize(k)}</strong> not computed: {why}</li>)}</ul>
            )}
          </>
        )}
        <p className="mt-2 text-xs text-slate-600">Targets are initial hypotheses; actuals are measured from privacy-safe events. Visitors can opt out from the site footer, and Do Not Track is honoured.</p>
      </Card>
    </>
  );
}
