"use client";
import { useState } from "react";
import Link from "next/link";
import { PublicShell } from "@/components/public-shell";
import { Button, ErrorBox, SyntheticBanner } from "@/components/ui";
import { api, saveDownload } from "@/lib/api";
import { track } from "@/lib/analytics";

export default function SampleWorkbookPage() {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [done, setDone] = useState(false);
  async function get() {
    setBusy(true); setErr(null);
    try {
      saveDownload(await api.platform.sampleWorkbook(), "sample-workpaper.xlsx");
      track("sample_workbook_download");
      setDone(true);
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <PublicShell>
      <div className="mx-auto max-w-3xl px-4 py-12">
        <h1 className="text-3xl font-bold text-slate-900">Free sample workpaper (Excel)</h1>
        <p className="mt-3 text-lg text-slate-700">See exactly what you get: a formula-driven workbook with a summary, bank-vs-books tie-out, AIS / 26AS schedules, an exception register and a sources sheet that references the page each figure came from.</p>
        <div className="mt-6"><SyntheticBanner>Built from a generated sample pack. No real taxpayer is represented.</SyntheticBanner></div>
        <ul className="mt-6 list-disc space-y-1 pl-6 text-slate-800">
          <li>Formulas, not pasted values: totals recompute when you edit.</li>
          <li>Every document-derived line carries file, page and region references.</li>
          <li>Draft / Approved status and the template, rule-pack and parser versions are printed on the summary sheet.</li>
        </ul>
        <div className="mt-8 flex flex-wrap items-center gap-3">
          <Button size="lg" onClick={get} busy={busy}>Download sample workbook (.xlsx)</Button>
          <span className="text-sm text-slate-600">No email or signup needed.</span>
        </div>
        <div className="mt-4"><ErrorBox error={err} title="Download failed" /></div>
        {done && (
          <div className="mt-8 rounded-lg border border-slate-200 bg-slate-50 p-5">
            <h2 className="font-semibold text-slate-900">Next: build one from documents in about a minute</h2>
            <p className="mt-1 text-sm text-slate-700">Run the 3-step trial on a synthetic pack, then click any number to see its source.</p>
            <div className="mt-3 flex gap-3"><Link className="rounded-md bg-brand px-4 py-2 text-sm font-medium text-brand-ink" href="/#try">Run the trial</Link><Link className="rounded-md border border-slate-300 px-4 py-2 text-sm font-medium" href="/signup">Create firm account</Link></div>
          </div>
        )}
      </div>
    </PublicShell>
  );
}
