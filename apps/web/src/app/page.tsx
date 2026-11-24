import Link from "next/link";
import { PublicShell } from "@/components/public-shell";
import { DemoTrial } from "@/components/demo-trial";
import { TrackView } from "@/components/track-view";

const STEPS = [
  { t: "Upload", d: "Drop a whole folder: bank statements, ledgers, AIS/TIS, 26AS / Form 168, Form 16, GSTR-2B. Virus, type and size checks on every file; one bad file never loses the others." },
  { t: "Analyze", d: "Documents are classified and extracted with page-level evidence. Deterministic rules tie out bank vs books, AIS vs books and 26AS vs books. Low-confidence values go to a review queue." },
  { t: "Export", d: "Download a formula-driven Excel workpaper, an indexed PDF binder and an exception CSV, clearly labelled Draft or Approved after maker-checker review." },
];
const PROOF = [
  ["Click any number → see the source", "Every figure opens the source page with the exact region highlighted, the snippet and the parser version."],
  ["Deterministic money", "Totals and matches are computed by rules on integer paise. AI explains and drafts; it never changes a number."],
  ["Visible review gates", "Export is blocked while a critical amount is unresolved. Authors cannot approve their own work when four-eyes is on."],
  ["India-first and year-aware", "Income-tax Act 1961 years and the Income-tax Act 2025 “tax year” (from 1 Apr 2026) are both tracked on every engagement."],
  ["Privacy-controlled AI", "Per-firm AI switch, redaction before any model call, approved providers only, and an audit trail of every change."],
  ["No migration", "Keep Excel, Tally and Zoho. Import what you have, export an editable workbook."],
];

export default function Landing() {
  return (
    <PublicShell>
      <TrackView event="landing_viewed" props={{ screen: "landing" }} />
      <section className="bg-gradient-to-b from-slate-50 to-white">
        <div className="mx-auto grid max-w-6xl gap-10 px-4 py-14 lg:grid-cols-[1.1fr_1fr] lg:items-start">
          <div>
            <p className="text-sm font-semibold uppercase tracking-wide text-brand">For Indian CA firms and tax teams</p>
            <h1 className="mt-2 text-3xl font-bold leading-tight text-slate-900 sm:text-4xl">
              Upload → Analyze → Export <span className="text-brand">evidenced, reviewer-ready workpapers</span>
            </h1>
            <p className="mt-4 max-w-xl text-lg text-slate-700">
              Turn a folder of client documents into tie-outs, exception lists and an Excel workpaper where every number links back to the page it came from.
            </p>
            <div className="mt-6 flex flex-wrap gap-3">
              <a href="#try" className="rounded-md bg-brand px-5 py-3 font-medium text-brand-ink">Try the 3-step sample</a>
              <Link href="/sample-workbook" className="rounded-md border border-slate-300 bg-white px-5 py-3 font-medium text-slate-800">Get a free sample workbook</Link>
            </div>
            <p className="mt-3 text-sm text-slate-600">No signup. Synthetic documents only. We do not file returns or give tax advice.</p>
          </div>
          <div id="try" className="scroll-mt-20">
            <h2 className="mb-2 text-lg font-semibold text-slate-900">Instant trial</h2>
            <DemoTrial />
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-12" aria-labelledby="how">
        <h2 id="how" className="text-2xl font-semibold text-slate-900">How it works</h2>
        <ol className="mt-6 grid gap-4 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <li key={s.t} className="rounded-lg border border-slate-200 bg-white p-5">
              <p className="text-sm font-semibold text-brand">Step {i + 1}</p>
              <h3 className="mt-1 text-lg font-semibold text-slate-900">{s.t}</h3>
              <p className="mt-2 text-sm text-slate-700">{s.d}</p>
            </li>
          ))}
        </ol>
      </section>

      <section className="bg-slate-50" aria-labelledby="why">
        <div className="mx-auto max-w-6xl px-4 py-12">
          <h2 id="why" className="text-2xl font-semibold text-slate-900">Built to be defensible</h2>
          <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {PROOF.map(([t, d]) => (
              <div key={t} className="rounded-lg border border-slate-200 bg-white p-5">
                <h3 className="font-semibold text-slate-900">{t}</h3>
                <p className="mt-1 text-sm text-slate-700">{d}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="mx-auto max-w-6xl px-4 py-12" aria-labelledby="free">
        <h2 id="free" className="text-2xl font-semibold text-slate-900">Free tools</h2>
        <div className="mt-6 grid gap-4 md:grid-cols-3">
          <Link href="/tools/bank-reconciliation" className="rounded-lg border border-slate-200 p-5 hover:border-brand"><h3 className="font-semibold">Bank reconciliation checker</h3><p className="mt-1 text-sm text-slate-700">Compare a bank CSV with a ledger CSV, or try the sample. Nothing is stored.</p></Link>
          <Link href="/tools/tax-checklist" className="rounded-lg border border-slate-200 p-5 hover:border-brand"><h3 className="font-semibold">Tax document checklist</h3><p className="mt-1 text-sm text-slate-700">What to collect for an engagement, by type and financial year.</p></Link>
          <Link href="/compare" className="rounded-lg border border-slate-200 p-5 hover:border-brand"><h3 className="font-semibold">Excel & manual vs Evidenced</h3><p className="mt-1 text-sm text-slate-700">A fair comparison, including where Excel is still the right tool.</p></Link>
        </div>
      </section>
    </PublicShell>
  );
}
