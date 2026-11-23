"use client";
import { useState } from "react";
import type { Schedule } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { AutoResult, AutoTable } from "@/components/auto-table";
import { Badge, Card, ErrorBox, Loading, cx } from "@/components/ui";

const SCHEDULES: [string, string][] = [
  ["gst_summary", "GST summary"], ["gst_itc", "GST input tax credit (2B vs books)"], ["tds_by_section", "TDS by section"], ["tds_26as_tieout", "TDS vs 26AS / Form 168"],
];

export default function Schedules() {
  const { engagement: e } = useEngagement();
  const [code, setCode] = useState(e.engagement_type === "tds" ? "tds_by_section" : "gst_summary");
  const q = useQuery<Schedule>(() => api.workpapers.schedule(e.id, code), [e.id, code]);
  const s = q.data;
  const { rows, columns, totals, title, tax_year, regulation_version, rule_pack, code: _c, ...rest } = s ?? ({} as Schedule);
  return (
    <div className="space-y-4">
      <nav aria-label="Schedules" className="flex flex-wrap gap-2">
        {SCHEDULES.map(([c, l]) => <button key={c} onClick={() => setCode(c)} aria-pressed={code === c} className={cx("rounded-full border px-3 py-1 text-sm", code === c ? "border-brand bg-brand text-brand-ink" : "border-slate-300 bg-white")}>{l}</button>)}
      </nav>
      <Card title={title ?? SCHEDULES.find(([c]) => c === code)?.[1]} actions={s && <span className="flex flex-wrap gap-2">
        <Badge tone="blue">Tax year {tax_year ?? e.financial_year}</Badge>
        <Badge>{e.tax_law}</Badge>
        {regulation_version && <Badge tone="violet">Regulation v{regulation_version}</Badge>}
        {rule_pack && <Badge>Rule pack {rule_pack}</Badge>}
      </span>}>
        {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : s && (
          <div className="space-y-4">
            <p className="text-xs text-slate-600">Rates and sections come from the SME-reviewed rule pack for this tax year (including 1961 → 2025 Act section mapping where relevant). Click a figure to open its source row.</p>
            {rows && <AutoTable rows={rows} columns={columns} engagementId={e.id} caption="Schedule rows" />}
            {totals && <div><h3 className="mb-1 text-sm font-semibold">Totals</h3><AutoResult data={totals} engagementId={e.id} /></div>}
            {Object.keys(rest).length > 0 && <AutoResult data={rest} engagementId={e.id} />}
          </div>
        )}
      </Card>
    </div>
  );
}
