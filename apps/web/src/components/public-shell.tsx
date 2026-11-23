"use client";
import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { analyticsOptedOut, setAnalyticsOptOut } from "@/lib/analytics";

export function Logo({ className = "" }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2 font-semibold text-slate-900 ${className}`}>
      <svg viewBox="0 0 24 24" className="h-6 w-6 text-brand" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3" fill="currentColor" /><path d="M7 12.5l3 3 7-7" stroke="#fff" strokeWidth="2.2" fill="none" strokeLinecap="round" strokeLinejoin="round" /></svg>
      Evidenced
    </span>
  );
}

export function PublicShell({ children }: { children: ReactNode }) {
  const [menu, setMenu] = useState(false);
  const links = [
    ["/#try", "Try it free"], ["/sample-workbook", "Sample workbook"], ["/tools/bank-reconciliation", "Bank rec checker"],
    ["/tools/tax-checklist", "Document checklist"], ["/compare", "Compare"],
  ];
  return (
    <div className="flex min-h-screen flex-col bg-white">
      <header className="border-b border-slate-200 bg-white">
        <nav className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-3" aria-label="Main">
          <Link href="/" aria-label="Evidenced home"><Logo /></Link>
          <button className="rounded p-2 text-slate-700 md:hidden" aria-expanded={menu} aria-controls="pubnav" onClick={() => setMenu(!menu)}>Menu</button>
          <ul id="pubnav" className={`${menu ? "flex" : "hidden"} absolute left-0 right-0 top-14 z-20 flex-col gap-1 border-b border-slate-200 bg-white p-4 md:static md:flex md:flex-row md:items-center md:gap-5 md:border-0 md:p-0`}>
            {links.map(([href, label]) => <li key={href}><Link href={href} className="text-sm text-slate-700 hover:text-brand">{label}</Link></li>)}
            <li><Link href="/login" className="text-sm font-medium text-slate-800 hover:text-brand">Log in</Link></li>
            <li><Link href="/signup" className="rounded-md bg-brand px-3 py-1.5 text-sm font-medium text-brand-ink">Create firm account</Link></li>
          </ul>
        </nav>
      </header>
      <main id="main" className="flex-1">{children}</main>
      <Footer />
    </div>
  );
}

function Footer() {
  const [optOut, setOpt] = useState(false);
  useEffect(() => setOpt(analyticsOptedOut()), []);
  return (
    <footer className="border-t border-slate-200 bg-slate-50">
      <div className="mx-auto grid max-w-6xl gap-6 px-4 py-8 text-sm text-slate-700 sm:grid-cols-3">
        <div>
          <Logo />
          <p className="mt-2">Workpaper preparation and evidence for Indian tax and accounting firms. Not a tax-filing service and not tax advice: a qualified professional reviews and approves every output.</p>
        </div>
        <ul className="space-y-1">
          <li><Link href="/tools/bank-reconciliation" className="hover:text-brand">Free bank reconciliation checker</Link></li>
          <li><Link href="/tools/tax-checklist" className="hover:text-brand">Tax document checklist</Link></li>
          <li><Link href="/sample-workbook" className="hover:text-brand">Free sample workbook</Link></li>
          <li><Link href="/compare" className="hover:text-brand">Excel vs Evidenced</Link></li>
        </ul>
        <div>
          <p className="font-medium text-slate-900">Privacy</p>
          <p className="mt-1">We record only anonymous product events (no document contents). Do Not Track is honoured.</p>
          <label className="mt-2 flex items-center gap-2">
            <input type="checkbox" checked={optOut} onChange={(e) => { setAnalyticsOptOut(e.target.checked); setOpt(analyticsOptedOut()); }} />
            Opt out of product analytics
          </label>
        </div>
      </div>
    </footer>
  );
}
