import type { Metadata } from "next";
import Link from "next/link";
import { PublicShell } from "@/components/public-shell";
import { TrackView } from "@/components/track-view";

export const metadata: Metadata = {
  title: "Excel & manual workpapers vs Evidenced — a fair comparison",
  description: "When spreadsheets are enough, when they are not, and how an evidence-linked workflow compares with practice-management and document-extraction tools. Before/after workflow included.",
};

type Cell = { v: string; tone?: "good" | "mid" | "weak" };
const ROWS: { cap: string; excel: Cell; pm: Cell; ex: Cell; us: Cell }[] = [
  { cap: "Flexibility of layout and formulas", excel: { v: "Unlimited", tone: "good" }, pm: { v: "Limited to the tool", tone: "mid" }, ex: { v: "Export-dependent", tone: "mid" }, us: { v: "Editable Excel export + template builder", tone: "good" } },
  { cap: "Getting figures out of PDFs and scans", excel: { v: "Manual re-keying", tone: "weak" }, pm: { v: "Usually renaming / classification", tone: "mid" }, ex: { v: "OCR and extraction", tone: "good" }, us: { v: "Extraction with page + region evidence; low confidence → review queue", tone: "good" } },
  { cap: "Click a number to see its source", excel: { v: "Only if you add hyperlinks by hand", tone: "weak" }, pm: { v: "Document-level at best", tone: "mid" }, ex: { v: "Varies; often page-level", tone: "mid" }, us: { v: "Every document-derived number, with highlighted region", tone: "good" } },
  { cap: "Bank vs books, AIS/TIS, 26AS matching", excel: { v: "VLOOKUP / manual ticking", tone: "weak" }, pm: { v: "Not the focus", tone: "weak" }, ex: { v: "Varies by market (often US-focused)", tone: "mid" }, us: { v: "Deterministic, versioned rules; India-first", tone: "good" } },
  { cap: "Exception workflow (assign, reason, due date)", excel: { v: "Comments and colours", tone: "weak" }, pm: { v: "Tasks, not tied to rows", tone: "mid" }, ex: { v: "Limited", tone: "mid" }, us: { v: "Resolve/waive requires a recorded reason", tone: "good" } },
  { cap: "Maker-checker review and audit trail", excel: { v: "File versions / email", tone: "weak" }, pm: { v: "Workflow stages", tone: "good" }, ex: { v: "Limited", tone: "mid" }, us: { v: "Draft → in review → approved; four-eyes; append-only audit", tone: "good" } },
  { cap: "Client portal, e-sign, billing, CRM", excel: { v: "No", tone: "weak" }, pm: { v: "Core strength", tone: "good" }, ex: { v: "Some", tone: "mid" }, us: { v: "Document requests + checklist only; we are not a practice-management suite", tone: "mid" } },
  { cap: "Return filing", excel: { v: "No", tone: "weak" }, pm: { v: "Via integrations", tone: "mid" }, ex: { v: "Feeds tax software", tone: "good" }, us: { v: "No — we export to your filing tool (ITR JSON / CSV)", tone: "mid" } },
  { cap: "Cost and learning curve", excel: { v: "Already paid for, known", tone: "good" }, pm: { v: "Subscription + setup", tone: "mid" }, ex: { v: "Per-return pricing (typical)", tone: "mid" }, us: { v: "Credits per document/page/workpaper, shown before upload", tone: "mid" } },
];
const TONE = { good: "bg-emerald-50 text-emerald-900", mid: "bg-white text-slate-800", weak: "bg-amber-50 text-amber-950" };

export default function Compare() {
  return (
    <PublicShell>
      <TrackView event="landing_viewed" props={{ screen: "compare" }} />
      <div className="mx-auto max-w-6xl px-4 py-12">
        <h1 className="text-3xl font-bold text-slate-900">Excel & manual workpapers vs an evidence-linked workflow</h1>
        <p className="mt-3 max-w-3xl text-lg text-slate-700">Spreadsheets are flexible and familiar, and for small, simple engagements they are often enough. This page sets out, as fairly as we can, where each approach is strong and where it costs reviewer time.</p>

        <section className="mt-8" aria-labelledby="ba">
          <h2 id="ba" className="text-xl font-semibold">Before and after: one bank-vs-books tie-out</h2>
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-slate-200 p-5">
              <h3 className="font-semibold">Manual / Excel</h3>
              <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm text-slate-700">
                <li>Download statements; re-key or copy-paste rows from PDF.</li>
                <li>Build VLOOKUPs or tick entries against the ledger.</li>
                <li>Note differences in a comments column.</li>
                <li>Reviewer asks “where does this number come from?” and someone opens the PDF to find it.</li>
                <li>Email the workbook back and forth for sign-off.</li>
              </ol>
            </div>
            <div className="rounded-lg border border-brand/40 bg-blue-50/40 p-5">
              <h3 className="font-semibold">Evidenced</h3>
              <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm text-slate-700">
                <li>Drop the statement and ledger; rows are extracted with page and region references.</li>
                <li>Run bank vs books: exact and tolerance matches are computed by versioned rules.</li>
                <li>Each exception shows both rows; assign it, resolve or waive with a reason.</li>
                <li>The reviewer clicks any figure to see the highlighted source.</li>
                <li>Submit → approve (four-eyes); export Excel + PDF binder labelled APPROVED.</li>
              </ol>
            </div>
          </div>
          <p className="mt-2 text-xs text-slate-600">Time savings depend on document quality and volume; we don’t publish savings claims until pilot measurements exist.</p>
        </section>

        <section className="mt-10" aria-labelledby="tbl">
          <h2 id="tbl" className="text-xl font-semibold">Capability comparison by approach</h2>
          <div className="mt-4 overflow-x-auto">
            <table className="min-w-full border border-slate-200 text-sm">
              <caption className="sr-only">Comparison of Excel/manual, practice-management tools, document-extraction tools and Evidenced</caption>
              <thead className="bg-slate-50"><tr>
                {["Capability", "Excel / manual", "Practice-management suites", "Document-extraction tools", "Evidenced"].map((h) => <th key={h} scope="col" className="border-b border-slate-200 px-3 py-2 text-left font-semibold">{h}</th>)}
              </tr></thead>
              <tbody>
                {ROWS.map((r) => (
                  <tr key={r.cap}>
                    <th scope="row" className="border-b border-slate-100 px-3 py-2 text-left font-medium text-slate-900">{r.cap}</th>
                    {[r.excel, r.pm, r.ex, r.us].map((c, i) => <td key={i} className={`border-b border-slate-100 px-3 py-2 ${TONE[c.tone ?? "mid"]}`}>{c.v}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-xs text-slate-600">Categories describe typical capabilities from vendors’ public documentation as of 2026; individual products differ and change. Check current vendor documentation before deciding. Tell us if anything here is out of date and we will correct it.</p>
        </section>

        <section className="mt-10 grid gap-4 md:grid-cols-2" aria-labelledby="fit">
          <div className="rounded-lg border border-slate-200 p-5">
            <h2 id="fit" className="font-semibold">Stay with Excel if…</h2>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700"><li>engagements have a handful of transactions,</li><li>source documents are already structured (CSV),</li><li>one person prepares and reviews.</li></ul>
          </div>
          <div className="rounded-lg border border-slate-200 p-5">
            <h2 className="font-semibold">Consider Evidenced if…</h2>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700"><li>you reconcile many bank / AIS / 26AS lines per client,</li><li>reviewers spend time locating sources,</li><li>you need maker-checker and an audit trail without leaving Excel.</li></ul>
          </div>
        </section>

        <div className="mt-10 flex flex-wrap gap-3">
          <Link href="/#try" className="rounded-md bg-brand px-5 py-3 font-medium text-brand-ink">Try it on a synthetic pack</Link>
          <Link href="/sample-workbook" className="rounded-md border border-slate-300 px-5 py-3 font-medium">Download the sample workbook</Link>
        </div>
      </div>
    </PublicShell>
  );
}
