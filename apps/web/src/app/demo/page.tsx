import Link from "next/link";
import { PublicShell } from "@/components/public-shell";
import { DemoTrial } from "@/components/demo-trial";

/** Target of every "try the demo" CTA the API returns (checklist tool, bank-rec tool, share links, referrals). */
export default function DemoPage() {
  return (
    <PublicShell>
      <div className="mx-auto max-w-4xl px-4 py-12">
        <h1 className="text-3xl font-bold text-slate-900">Try it on a synthetic sample — no signup</h1>
        <p className="mt-3 text-lg text-slate-700">Three steps: upload a generated pack of Indian tax documents, analyse it (classification, extraction with page evidence, bank-vs-books and Form 16-vs-26AS tie-outs), and download the evidenced Excel workpaper.</p>
        <div className="mt-6"><DemoTrial /></div>
        <p className="mt-4 text-sm text-slate-600">Ready for your own documents? <Link className="font-medium text-brand underline" href="/signup">Create a firm account</Link>.</p>
      </div>
    </PublicShell>
  );
}
