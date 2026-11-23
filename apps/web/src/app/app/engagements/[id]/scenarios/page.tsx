"use client";
import { useState, type FormEvent } from "react";
import { formatINR, parseINR, type ScenarioOut } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { AiDraft, Badge, Button, Card, ErrorBox, KeyValues, Table, TextField, td, renderValue } from "@/components/ui";

const INPUTS: [string, string, string][] = [
  ["additional_income", "Additional income not in documents (₹)", "e.g. interest you expect to receive"],
  ["deduction_80c", "Section 80C investments (₹)", "old regime only"],
  ["deduction_80d", "Section 80D health insurance (₹)", "old regime only"],
  ["hra_exemption", "HRA exemption (₹)", "old regime only"],
  ["home_loan_interest", "Home-loan interest, self-occupied (₹)", "old regime only"],
];

export default function Scenarios() {
  const { engagement: e } = useEngagement();
  const [vals, setVals] = useState<Record<string, string>>({});
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [out, setOut] = useState<ScenarioOut | null>(null);
  const run = useAction(async () => {
    const assumptions: Record<string, unknown> = { regimes: ["old", "new"], tax_year: e.financial_year };
    for (const [k] of INPUTS) { const p = vals[k] ? parseINR(vals[k]) : null; if (p !== null) assumptions[`${k}_paise`] = p; }
    setOut(await api.ai.scenarios(e.id, assumptions));
  });
  function submit(ev: FormEvent) {
    ev.preventDefault();
    const bad: Record<string, string> = {};
    for (const [k] of INPUTS) { try { if (vals[k]) parseINR(vals[k]); } catch { bad[k] = "Enter an amount like 1,50,000"; } }
    setErrs(bad);
    if (!Object.keys(bad).length) void run.run();
  }
  return (
    <div className="grid gap-5 xl:grid-cols-[1fr_2fr]">
      <Card title="What-if scenario (F-037)">
        <p className="mb-3 text-sm text-slate-700">Computes tax deterministically from <strong>verified figures</strong> in this engagement plus the assumptions you enter. Compares old and new regimes for FY {e.financial_year} ({e.tax_law}).</p>
        <form className="space-y-3" onSubmit={submit}>
          {INPUTS.map(([k, l, h]) => <TextField key={k} label={l} hint={h} inputMode="decimal" value={vals[k] ?? ""} error={errs[k]} onChange={(ev) => setVals({ ...vals, [k]: ev.target.value })} />)}
          <ErrorBox error={run.error} />
          <Button type="submit" busy={run.busy}>Compute scenarios</Button>
        </form>
      </Card>
      <Card title="Results">
        <div role="note" className="mb-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950"><strong>Not filing advice.</strong> An illustration for discussion with a qualified professional. Assumptions, formula and limitations are shown below.</div>
        {!out ? <p className="text-sm text-slate-600">Enter assumptions and compute.</p> : (
          <div className="space-y-4">
            <Table head={["Scenario", "Taxable income", "Tax payable"]} caption="Scenario results">
              {out.results.map((r, i) => <tr key={i}><td className={td}>{r.name ?? r.regime ?? `Scenario ${i + 1}`}</td><td className={`${td} num text-right`}>{formatINR(r.taxable_income_paise ?? null)}</td><td className={`${td} num text-right font-semibold`}>{formatINR(r.tax_paise)}</td></tr>)}
            </Table>
            <div><h3 className="text-sm font-semibold">Assumptions</h3>{Array.isArray(out.assumptions) ? <ul className="list-disc pl-5 text-sm">{out.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul> : <KeyValues data={out.assumptions} format={(k, v) => (k.endsWith("_paise") && typeof v === "number" ? formatINR(v) : renderValue(v))} />}</div>
            {out.formula && <div><h3 className="text-sm font-semibold">Formula</h3><pre className="overflow-x-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs">{Array.isArray(out.formula) ? out.formula.join("\n") : out.formula}</pre></div>}
            {!!out.limitations?.length && <div><h3 className="text-sm font-semibold">Limitations</h3><ul className="list-disc pl-5 text-sm">{out.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></div>}
            {out.explanation && <div className="rounded border border-violet-200 bg-violet-50/50 p-3 text-sm"><AiDraft /><p className="mt-1 whitespace-pre-wrap">{out.explanation}</p><p className="mt-1 text-xs text-slate-600">The explanation is AI-written; all amounts above are computed by the deterministic tax calculator.</p></div>}
            {out.tax_year && <Badge>Tax year {out.tax_year}</Badge>}
            {out.disclaimer && <p className="text-xs text-slate-600">{out.disclaimer}</p>}
          </div>
        )}
      </Card>
    </div>
  );
}
