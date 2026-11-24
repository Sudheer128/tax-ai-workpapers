"use client";
import { useState, type FormEvent } from "react";
import { formatINR, parseINR, type RegimeResult, type ScenarioAssumptions, type ScenarioOut } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { AiDraft, Badge, Button, Card, ErrorBox, SelectField, Table, TextField, Toggle, humanize, td } from "@/components/ui";

/** Income heads and deductions accepted by the tax calculator (taxai.taxcalc.engine). Amounts are entered in rupees, sent as paise. */
const INCOME: [string, string][] = [
  ["salary", "Salary (₹)"], ["house_property", "Income from house property (₹)"], ["business", "Business / profession (₹)"], ["other_sources", "Other sources, e.g. interest (₹)"],
];
const DEDUCTIONS: [string, string][] = [
  ["80C", "Section 80C (₹)"], ["80CCD1B", "Section 80CCD(1B) NPS (₹)"], ["80D_self", "Section 80D health insurance, self (₹)"], ["80TTA", "Section 80TTA savings interest (₹)"],
];
const ROWS: [keyof RegimeResult, string][] = [
  ["gross_total_income_paise", "Gross total income"], ["standard_deduction_paise", "Standard deduction"], ["total_deductions_paise", "Chapter VI-A deductions"],
  ["taxable_income_paise", "Taxable income"], ["slab_tax_paise", "Tax on slabs"], ["rebate_87a_paise", "Rebate u/s 87A"],
  ["surcharge_paise", "Surcharge"], ["cess_paise", "Health & education cess"], ["total_tax_paise", "Total tax"],
];

export default function Scenarios() {
  const { engagement: e } = useEngagement();
  const [vals, setVals] = useState<Record<string, string>>({});
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [age, setAge] = useState("below_60");
  const [resident, setResident] = useState(true);
  const [out, setOut] = useState<ScenarioOut | null>(null);
  const run = useAction(async () => {
    const pick = (keys: [string, string][], prefix: string) =>
      Object.fromEntries(keys.filter(([k]) => vals[prefix + k]).map(([k]) => [k, parseINR(vals[prefix + k]) as number]));
    const assumptions: ScenarioAssumptions = { tax_year: e.financial_year, age_category: age, resident, income: pick(INCOME, "i."), deductions: pick(DEDUCTIONS, "d.") };
    setOut(await api.ai.scenarios(e.id, assumptions));
  });
  function submit(ev: FormEvent) {
    ev.preventDefault();
    const bad: Record<string, string> = {};
    for (const [k, v] of Object.entries(vals)) { try { if (v) parseINR(v); } catch { bad[k] = "Enter an amount like 1,50,000"; } }
    setErrs(bad);
    if (!Object.keys(bad).length) void run.run();
  }
  const field = (prefix: string) => ([k, l]: [string, string]) => (
    <TextField key={prefix + k} label={l} inputMode="decimal" value={vals[prefix + k] ?? ""} error={errs[prefix + k]} onChange={(ev) => setVals({ ...vals, [prefix + k]: ev.target.value })} />
  );
  return (
    <div className="grid gap-5 xl:grid-cols-[1fr_2fr]">
      <Card title="What-if scenario (F-037)">
        <p className="mb-3 text-sm text-slate-700">Computes tax deterministically from <strong>verified figures</strong> in this engagement; anything you enter overrides them as an assumption. Compares old and new regimes for FY {e.financial_year} ({e.tax_law}).</p>
        <form className="space-y-3" onSubmit={submit}>
          <h3 className="text-sm font-semibold">Income (leave blank to use the engagement's verified figures)</h3>
          {INCOME.map(field("i."))}
          <h3 className="text-sm font-semibold">Deductions (old regime)</h3>
          {DEDUCTIONS.map(field("d."))}
          <SelectField label="Age" value={age} onChange={(ev) => setAge(ev.target.value)}><option value="below_60">Below 60</option><option value="60_to_80">60 to 80</option><option value="80_plus">80 and above</option></SelectField>
          <Toggle checked={resident} onChange={setResident} label="Resident" />
          <ErrorBox error={run.error} />
          <Button type="submit" busy={run.busy}>Compute scenarios</Button>
        </form>
      </Card>
      <Card title="Results">
        <div role="note" className="mb-3 rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950"><strong>Not filing advice.</strong> An illustration for discussion with a qualified professional. Assumptions, formulas and limitations are shown below.</div>
        {!out ? <p className="text-sm text-slate-600">Enter assumptions and compute.</p> : (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Badge tone="blue">Tax year {out.tax_year}</Badge>
              <Badge title={out.rates.status}>Rates {out.rates.code} v{out.rates.version}</Badge>
              {out.lower_regime && <Badge tone="green">{humanize(out.lower_regime)} regime is lower by {formatINR(out.difference_paise)}</Badge>}
            </div>
            <Table head={["", "Old regime", "New regime"]} caption="Scenario results">
              {ROWS.map(([k, l]) => <tr key={k}><td className={td}>{l}</td><td className={`${td} num text-right ${k === "total_tax_paise" ? "font-semibold" : ""}`}>{formatINR(out.results.old[k] as number)}</td><td className={`${td} num text-right ${k === "total_tax_paise" ? "font-semibold" : ""}`}>{formatINR(out.results.new[k] as number)}</td></tr>)}
            </Table>
            <div><h3 className="text-sm font-semibold">Inputs used</h3>
              <Table head={["Input", "Amount", "Source"]}>
                {out.inputs.map((i) => <tr key={i.input}><td className={td}>{humanize(i.input)}</td><td className={`${td} num text-right`}>{formatINR(i.value_paise)}</td><td className={td}>{humanize(i.source)}{i.overrides_verified && <Badge tone="amber" className="ml-1">overrides verified figure</Badge>}</td></tr>)}
              </Table>
            </div>
            <div><h3 className="text-sm font-semibold">Assumptions</h3><ul className="list-disc pl-5 text-sm">{out.assumptions.map((a, i) => <li key={i}>{a}</li>)}</ul></div>
            <details><summary className="cursor-pointer text-sm font-semibold">Formulas (step by step)</summary>
              <div className="mt-2 grid gap-3 md:grid-cols-2">
                {(["old", "new"] as const).map((r) => <div key={r}><p className="text-xs font-semibold uppercase">{r} regime</p><pre className="overflow-x-auto whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs">{out.formulas[r].join("\n")}</pre></div>)}
              </div>
            </details>
            {out.limitations.length > 0 && <div><h3 className="text-sm font-semibold">Limitations</h3><ul className="list-disc pl-5 text-sm">{out.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul></div>}
            {out.explanation && <div className="rounded border border-violet-200 bg-violet-50/50 p-3 text-sm"><AiDraft /><p className="mt-1 whitespace-pre-wrap">{out.explanation.text}</p><p className="mt-1 text-xs text-slate-600">The explanation is AI-written; all amounts above are computed by the deterministic tax calculator.</p></div>}
            <p className="text-xs text-slate-600">{out.disclaimer}</p>
          </div>
        )}
      </Card>
    </div>
  );
}
