"use client";
import { useState } from "react";
import Link from "next/link";
import { formatINR, type PublicBankRecResult, type PublicRecRow } from "@taxai/shared-ts";
import { PublicShell } from "@/components/public-shell";
import { Badge, Button, ErrorBox, Stat, StatusChip, Table, td, fmtDate, humanize } from "@/components/ui";
import { api } from "@/lib/api";
import { track } from "@/lib/analytics";

export default function BankRecTool() {
  const [bank, setBank] = useState<File | null>(null);
  const [ledger, setLedger] = useState<File | null>(null);
  const [res, setRes] = useState<PublicBankRecResult | null>(null);
  const [busy, setBusy] = useState<"own" | "sample" | null>(null);
  const [err, setErr] = useState<unknown>(null);

  async function run(mode: "own" | "sample") {
    setBusy(mode); setErr(null); setRes(null);
    try {
      const r = mode === "sample" ? await api.platform.publicBankRec("sample")
        : await api.platform.publicBankRec({ bank: bank!, ledger: ledger!, bankName: bank!.name, ledgerName: ledger!.name });
      setRes(r);
      track("bank_rec_tool_used", { source: mode });
    } catch (e) { setErr(e); } finally { setBusy(null); }
  }

  const s = res?.summary;
  const cta = res?.cta;
  const row = (r: PublicRecRow | null) => r ? `${fmtDate(r.date)} · ${r.description}${r.reference ? ` · ${r.reference}` : ""}` : "—";

  return (
    <PublicShell>
      <div className="mx-auto max-w-5xl px-4 py-12">
        <h1 className="text-3xl font-bold text-slate-900">Free bank reconciliation checker</h1>
        <p className="mt-3 max-w-3xl text-lg text-slate-700">Compare a bank statement CSV with your ledger (cash book) CSV. Exact and tolerance matching on date and amount shows what is missing in the books, missing in the bank, or differs.</p>
        <div className="mt-4 rounded-md border border-blue-200 bg-blue-50 p-3 text-sm text-blue-950">
          <strong>How your data is handled:</strong> files are processed in memory for this one check and are not stored. Please remove account numbers and names before uploading, or use the sample.
        </div>

        <div className="mt-6 grid gap-4 rounded-lg border border-slate-200 bg-white p-5 md:grid-cols-[1fr_1fr_auto] md:items-end">
          <div>
            <label htmlFor="bank" className="text-sm font-medium text-slate-800">Bank statement (CSV)</label>
            <input id="bank" type="file" accept=".csv,text/csv" className="mt-1 block w-full text-sm" onChange={(e) => setBank(e.target.files?.[0] ?? null)} />
          </div>
          <div>
            <label htmlFor="ledger" className="text-sm font-medium text-slate-800">Ledger / cash book (CSV)</label>
            <input id="ledger" type="file" accept=".csv,text/csv" className="mt-1 block w-full text-sm" onChange={(e) => setLedger(e.target.files?.[0] ?? null)} />
          </div>
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => run("own")} disabled={!bank || !ledger} busy={busy === "own"}>Check my files</Button>
            <Button variant="secondary" onClick={() => run("sample")} busy={busy === "sample"}>Use sample data</Button>
          </div>
          <p className="text-xs text-slate-600 md:col-span-3">Expected columns: date, description, debit/credit (or amount), optionally reference. Amounts in rupees, e.g. 1,23,456.78.</p>
        </div>

        <div className="mt-4"><ErrorBox error={err} title="Check failed" /></div>

        {res && s && (
          <div className="mt-8 space-y-6" aria-live="polite" data-testid="bankrec-result">
            {res.sample && <p className="text-sm font-medium text-violet-800">Result based on synthetic sample data.</p>}
            <p className="text-xs text-slate-600">{res.disclaimer}</p>
            <div className="grid gap-3 sm:grid-cols-4">
              <Stat label="Matched" value={String(s.matched)} tone="green" hint={`${s.matched_exact} exact · ${s.matched_tolerance} within tolerance`} />
              <Stat label="Discrepancies" value={String(s.discrepancies)} tone={s.discrepancies ? "amber" : undefined} />
              <Stat label="Bank net" value={formatINR(s.bank_net_paise)} hint={`${s.bank_rows} rows`} />
              <Stat label="Ledger net" value={formatINR(s.ledger_net_paise)} hint={`${s.ledger_rows} rows · difference ${formatINR(s.difference_paise)}`} />
            </div>
            <p className="text-xs text-slate-600">Rules: {res.rules.note} (engine {res.engine_version})</p>
            {res.warnings.length > 0 && <ul className="list-disc pl-5 text-sm text-amber-900">{res.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
            {Object.keys(s.discrepancies_by_kind).length > 0 && (
              <div className="flex flex-wrap gap-2">{Object.entries(s.discrepancies_by_kind).map(([k, v]) => <Badge key={k} tone="amber">{humanize(k)}: {v.count} · {formatINR(v.amount_paise)}</Badge>)}</div>
            )}
            {res.discrepancies.length > 0 && (
              <section aria-labelledby="exc"><h2 id="exc" className="mb-2 text-lg font-semibold">Discrepancies</h2>
                <Table head={["Type", "Severity", "Bank row", "Ledger row", "Amount", "Why"]}>
                  {res.discrepancies.map((x, i) => <tr key={i}><td className={td}>{humanize(x.kind)}</td><td className={td}><StatusChip status={x.severity} /></td><td className={td}>{x.bank_row ? <>line {x.bank_row.line}: {row(x.bank_row)}</> : "—"}</td><td className={td}>{x.ledger_row ? <>line {x.ledger_row.line}: {row(x.ledger_row)}</> : "—"}</td><td className={`${td} num text-right`}>{formatINR(x.amount_paise)}</td><td className={`${td} text-xs`}>{x.explanation}</td></tr>)}
                </Table>
              </section>
            )}
            {res.matches.length > 0 && (
              <details className="rounded-lg border border-slate-200 bg-white p-4"><summary className="cursor-pointer text-sm font-medium">Matched pairs ({res.matches.length}{res.truncated ? "+, truncated" : ""})</summary>
                <div className="mt-3"><Table head={["Bank", "Ledger", "Match", "Amount", "Diff"]}>
                  {res.matches.map((m, i) => <tr key={i}><td className={td}>{row(m.bank_row)}</td><td className={td}>{row(m.ledger_row)}</td><td className={td}>{m.match_type}{m.date_diff_days ? ` (${m.date_diff_days} d)` : ""}</td><td className={`${td} num text-right`}>{formatINR(m.bank_row.amount_paise)}</td><td className={`${td} num text-right`}>{formatINR(m.diff_paise)}</td></tr>)}
                </Table></div>
              </details>
            )}
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-5">
              <h2 className="font-semibold text-slate-900">{cta?.headline ?? "Get this as an evidenced workpaper"}</h2>
              <p className="mt-1 text-sm text-slate-700">{cta?.text} In the full product each exception links to the exact statement row and page, can be assigned and resolved with a recorded reason, and flows into an Excel workpaper.</p>
              <div className="mt-3 flex flex-wrap gap-3"><Link className="rounded-md bg-brand px-4 py-2 text-sm font-medium text-brand-ink" href={cta?.signup_url.startsWith("/") ? cta.signup_url : "/signup"}>Create firm account</Link><Link className="rounded-md border border-slate-300 px-4 py-2 text-sm font-medium" href="/#try">Run the 3-step trial</Link></div>
            </div>
          </div>
        )}
      </div>
    </PublicShell>
  );
}
