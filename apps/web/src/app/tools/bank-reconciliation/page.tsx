"use client";
import { useState } from "react";
import Link from "next/link";
import { formatINR, type PublicBankRecResult } from "@taxai/shared-ts";
import { PublicShell } from "@/components/public-shell";
import { Button, ErrorBox, KeyValues, Stat, Table, td, fmtDate, humanize } from "@/components/ui";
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
      const r = mode === "sample" ? await api.platform.publicBankRec("sample") : await api.platform.publicBankRec({ bank: bank ?? undefined, ledger: ledger ?? undefined });
      setRes(r);
      track("tool_bankrec_run", { mode });
    } catch (e) { setErr(e); } finally { setBusy(null); }
  }

  const s = res?.summary ?? {};
  const cta = typeof res?.cta === "string" ? { text: res.cta, url: "/signup" } : res?.cta;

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

        {res && (
          <div className="mt-8 space-y-6" aria-live="polite">
            {res.synthetic && <p className="text-sm font-medium text-violet-800">Result based on synthetic sample data.</p>}
            <div className="grid gap-3 sm:grid-cols-3">
              <Stat label="Matched" value={String(s.matched ?? res.matches?.length ?? 0)} tone="green" />
              <Stat label="Exceptions" value={String(s.exceptions ?? res.exceptions?.length ?? 0)} tone={(s.exceptions ?? 0) ? "amber" : undefined} />
              <Stat label="Difference" value={s.difference_paise !== undefined ? formatINR(s.difference_paise) : "—"} />
            </div>
            <details className="rounded-lg border border-slate-200 bg-white p-4"><summary className="cursor-pointer text-sm font-medium">All summary figures</summary><div className="mt-3"><KeyValues data={s} format={(k, v) => k.endsWith("_paise") && typeof v === "number" ? formatINR(v) : String(v ?? "—")} /></div></details>
            {!!res.exceptions?.length && (
              <section aria-labelledby="exc"><h2 id="exc" className="mb-2 text-lg font-semibold">Exceptions</h2>
                <Table head={["Type", "Date", "Description", "Side", "Amount"]}>
                  {res.exceptions.map((x, i) => <tr key={i}><td className={td}>{humanize(x.kind)}</td><td className={td}>{fmtDate(x.txn_date ?? null)}</td><td className={td}>{x.description ?? "—"}</td><td className={td}>{x.side ?? "—"}</td><td className={`${td} num text-right`}>{formatINR(x.amount_paise)}</td></tr>)}
                </Table>
              </section>
            )}
            {!!res.matches?.length && (
              <details className="rounded-lg border border-slate-200 bg-white p-4"><summary className="cursor-pointer text-sm font-medium">Matched pairs ({res.matches.length})</summary>
                <div className="mt-3"><Table head={["Bank", "Ledger", "Match", "Diff"]}>
                  {res.matches.map((m, i) => <tr key={i}><td className={td}>{fmtDate(m.left.txn_date ?? null)} · {m.left.description} · {formatINR(m.left.amount_paise ?? null)}</td><td className={td}>{fmtDate(m.right.txn_date ?? null)} · {m.right.description} · {formatINR(m.right.amount_paise ?? null)}</td><td className={td}>{m.match_type}</td><td className={`${td} num`}>{formatINR(m.diff_paise ?? 0)}</td></tr>)}
                </Table></div>
              </details>
            )}
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-5">
              <h2 className="font-semibold text-slate-900">{cta?.text ?? "Get this as an evidenced workpaper"}</h2>
              <p className="mt-1 text-sm text-slate-700">In the full product each exception links to the exact statement row and page, can be assigned and resolved with a recorded reason, and flows into an Excel workpaper.</p>
              <div className="mt-3 flex flex-wrap gap-3"><Link className="rounded-md bg-brand px-4 py-2 text-sm font-medium text-brand-ink" href={cta?.url && cta.url.startsWith("/") ? cta.url : "/signup"}>Create firm account</Link><Link className="rounded-md border border-slate-300 px-4 py-2 text-sm font-medium" href="/#try">Run the 3-step trial</Link></div>
            </div>
          </div>
        )}
      </div>
    </PublicShell>
  );
}
