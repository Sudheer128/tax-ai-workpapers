"use client";
import { useState } from "react";
import Link from "next/link";
import { TAX_LAW_LABEL, taxLawFor, type PublicChecklist } from "@taxai/shared-ts";
import { PublicShell } from "@/components/public-shell";
import { Badge, Button, ErrorBox, SelectField } from "@/components/ui";
import { api } from "@/lib/api";
import { track } from "@/lib/analytics";
import { ENGAGEMENT_TYPES, fyOptions } from "@/lib/options";

export default function ChecklistTool() {
  const years = fyOptions();
  const [type, setType] = useState("income_tax");
  const [fy, setFy] = useState(years[1]);
  const [data, setData] = useState<PublicChecklist | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [ticked, setTicked] = useState<Record<string, boolean>>({});

  async function load() {
    setBusy(true); setErr(null);
    try { setData(await api.platform.publicChecklist(type, fy)); setTicked({}); track("tool_checklist_view", { type, fy }); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const law = taxLawFor(fy);

  function downloadCsv() {
    if (!data) return;
    const rows = [["Document", "Required", "Have it"], ...data.items.map((i) => [i.label, i.required ? "Yes" : "Optional", ticked[i.code] ? "Yes" : "No"])];
    const csv = rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(",")).join("\r\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = `document-checklist-${type}-${fy}.csv`;
    a.click();
  }

  return (
    <PublicShell>
      <div className="mx-auto max-w-4xl px-4 py-12">
        <h1 className="text-3xl font-bold text-slate-900">Tax document checklist</h1>
        <p className="mt-3 text-lg text-slate-700">Pick the engagement type and year to see which documents to collect from your client. The checklist is versioned and changes with the law that applies to the year.</p>
        <div className="mt-6 grid gap-4 rounded-lg border border-slate-200 bg-white p-5 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
          <SelectField label="Engagement type" value={type} onChange={(e) => setType(e.target.value)}>
            {ENGAGEMENT_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </SelectField>
          <SelectField label="Financial year / tax year" value={fy} onChange={(e) => setFy(e.target.value)} hint={law ? TAX_LAW_LABEL[law] : undefined}>
            {years.map((y) => <option key={y} value={y}>{y}</option>)}
          </SelectField>
          <Button onClick={load} busy={busy}>Show checklist</Button>
        </div>
        <div className="mt-4"><ErrorBox error={err} /></div>
        {data && (
          <section className="mt-6 rounded-lg border border-slate-200 bg-white p-5" aria-live="polite">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-lg font-semibold">Checklist · {data.fy}</h2>
              <div className="flex gap-2">{data.tax_law && <Badge tone="blue">{data.tax_law}</Badge>}{data.version && <Badge>version {data.version}</Badge>}</div>
            </div>
            <ul className="mt-4 divide-y divide-slate-100">
              {data.items.map((i) => (
                <li key={i.code} className="flex items-start gap-3 py-2">
                  <input id={`ck-${i.code}`} type="checkbox" className="mt-1" checked={!!ticked[i.code]} onChange={(e) => setTicked({ ...ticked, [i.code]: e.target.checked })} />
                  <label htmlFor={`ck-${i.code}`} className="flex-1 text-sm">
                    <span className="font-medium text-slate-900">{i.label}</span> {i.required ? <Badge tone="amber">required</Badge> : <Badge>if applicable</Badge>}
                    {i.note && <span className="block text-slate-600">{i.note}</span>}
                  </label>
                </li>
              ))}
            </ul>
            <div className="mt-4 flex flex-wrap gap-3">
              <Button variant="secondary" onClick={downloadCsv}>Download as CSV</Button>
              <Link href="/signup" className="rounded-md bg-brand px-4 py-2 text-sm font-medium text-brand-ink">Send this checklist to a client (free account)</Link>
            </div>
            <p className="mt-3 text-xs text-slate-600">General guidance, reviewed against the rule pack for the year. Not tax advice: confirm requirements for your client’s facts.</p>
          </section>
        )}
      </div>
    </PublicShell>
  );
}
