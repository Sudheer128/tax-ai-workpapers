"use client";
import { use, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { Client, Engagement } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { EngagementCtx } from "@/lib/engagement";
import { fetchPulse, type Pulse } from "@/lib/pulse";
import { ErrorBox, Loading, StatusChip, cx, humanize } from "@/components/ui";

/**
 * The 15 engagement screens grouped into the four stages of the work (design E):
 * Collect → Review → Reconcile → Deliver. Tasks and Copilot are reachable from every stage.
 */
type Stage = { key: string; label: string; tabs: [string, string][] };
const STAGES: Stage[] = [
  { key: "overview", label: "Overview", tabs: [["", "Overview"]] },
  { key: "collect", label: "Collect", tabs: [["documents", "Documents"], ["checklist", "Checklist & requests"], ["integrations", "Import / export"]] },
  { key: "review", label: "Review", tabs: [["review", "Review queue"], ["transactions", "Transactions"], ["coding", "Coding"]] },
  { key: "reconcile", label: "Reconcile", tabs: [["reconciliations", "Reconciliations"], ["exceptions", "Exceptions"]] },
  { key: "deliver", label: "Deliver", tabs: [["workpapers", "Workpapers"], ["schedules", "Schedules"], ["scenarios", "Scenarios"], ["consolidation", "Consolidation"]] },
];
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const SIDE: [string, string][] = [["tasks", "Tasks"], ["copilot", "Ask Copilot"]];

export default function EngagementLayout({ children, params }: { children: ReactNode; params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const path = usePathname();
  const eng = useQuery<Engagement>(() => api.engagements.get(id), [id]);
  const clients = useQuery<Client[]>(() => api.clients.list(), []);
  const [pulse, setPulse] = useState<Pulse | null>(null);
  // Refresh the band's numbers when moving between screens (work done on one screen changes them).
  useEffect(() => { let live = true; fetchPulse(id).then((p) => { if (live) setPulse(p); }); return () => { live = false; }; }, [id, path]);

  if (eng.loading && !eng.data) return <div className="mx-auto max-w-[1400px] px-4 py-6 sm:px-6"><Loading /></div>;
  if (eng.error) return <div className="mx-auto max-w-[1400px] px-4 py-6 sm:px-6"><ErrorBox error={eng.error} title="Could not open engagement" /></div>;
  const e = eng.data!;
  const base = `/app/engagements/${id}`;
  const client = clients.data?.find((c) => c.id === e.client_id);
  const seg = path.slice(base.length).split("/")[1] ?? "";
  const stage = STAGES.find((s) => s.tabs.some(([t]) => t === seg)) ?? null;
  const counts: Record<string, { n: string; tone: string } | null> = {
    overview: null,
    collect: pulse ? { n: `${pulse.docs}`, tone: pulse.docs ? "text-[#86efac]" : "text-band-muted" } : null,
    review: pulse ? { n: `${pulse.review}`, tone: pulse.review ? "text-[#fcd34d]" : "text-[#86efac]" } : null,
    reconcile: pulse ? { n: `${pulse.exceptions}`, tone: pulse.criticalExceptions ? "text-[#fca5a5]" : pulse.exceptions ? "text-[#fcd34d]" : "text-[#86efac]" } : null,
    deliver: pulse ? { n: pulse.approved ? "✓" : `${pulse.workpapers}`, tone: pulse.approved ? "text-[#86efac]" : "text-band-muted" } : null,
  };
  const stats = pulse ? [
    { n: pulse.score != null ? `${pulse.score}%` : "—", l: "ready to file", c: "text-[#ffffff]" },
    { n: `${pulse.review}`, l: "fields to review", c: pulse.review ? "text-[#fcd34d]" : "text-[#86efac]" },
    { n: `${pulse.exceptions}`, l: "exceptions", c: pulse.criticalExceptions ? "text-[#fca5a5]" : pulse.exceptions ? "text-[#fcd34d]" : "text-[#86efac]" },
    { n: `${pulse.docs}`, l: "documents", c: "text-[#86efac]" },
  ] : [];

  return (
    <EngagementCtx.Provider value={{ engagement: e, reload: eng.reload }}>
      <section className="bg-band text-[#ffffff]">
        <div className="mx-auto flex max-w-[1400px] flex-col gap-5 px-4 pt-5 sm:px-6">
          <nav aria-label="Breadcrumb" className="text-[13px] text-band-muted">
            <Link href="/app/engagements" className="hover:text-[#ffffff]">Engagements</Link>
            {client && <> / <Link className="hover:text-[#ffffff]" href={`/app/clients/${client.id}`}>{client.name}</Link></>}
          </nav>
          <div className="flex flex-wrap items-end justify-between gap-5">
            <div className="flex min-w-0 flex-col gap-1.5">
              <p className="text-[13px] text-band-muted">
                {cap(humanize(e.engagement_type))} · FY {e.financial_year} · {e.tax_law === "ITA2025" ? "Income-tax Act 2025" : "Income-tax Act 1961"} · {e.jurisdiction}
              </p>
              <div className="flex flex-wrap items-center gap-3">
                <h1 className="font-display text-3xl font-bold tracking-tight sm:text-4xl">{e.name}</h1>
                <StatusChip status={e.status} />
              </div>
            </div>
            <div className="flex flex-wrap gap-7" aria-label="Engagement status">
              {stats.map((s) => (
                <div key={s.l} className="flex flex-col">
                  <span className={cx("font-display text-3xl font-bold leading-tight", s.c)}>{s.n}</span>
                  <span className="text-xs text-band-muted">{s.l}</span>
                </div>
              ))}
            </div>
          </div>
          <div className="-mx-4 flex items-end justify-between gap-3 overflow-x-auto px-4 sm:-mx-6 sm:px-6">
            <nav aria-label="Engagement stages" className="flex min-w-max gap-1">
              {STAGES.map((s) => {
                const active = stage?.key === s.key;
                const c = counts[s.key];
                return (
                  <Link key={s.key} href={s.tabs[0][0] ? `${base}/${s.tabs[0][0]}` : base} aria-current={active ? "page" : undefined}
                    className={cx("inline-flex items-center gap-2 rounded-t-xl px-4 py-2.5 text-sm font-semibold transition",
                      active ? "bg-page text-ink" : "text-band-muted hover:bg-band-2 hover:text-[#ffffff]")}>
                    {s.label}
                    {c && <span className={cx("rounded-full px-1.5 text-xs font-bold", active ? "bg-slate-200 text-slate-800" : cx("bg-band-2", c.tone))}>{c.n}</span>}
                  </Link>
                );
              })}
            </nav>
            <div className="flex min-w-max gap-2 pb-2">
              {SIDE.map(([t, l]) => (
                <Link key={t} href={`${base}/${t}`} aria-current={seg === t ? "page" : undefined}
                  className={cx("inline-flex h-9 items-center rounded-[10px] px-3.5 text-sm font-semibold",
                    t === "copilot" ? "bg-[#2563eb] text-[#ffffff] hover:bg-[#1d4ed8]" : "border border-band-line text-[#ffffff] hover:bg-band-2", seg === t && "ring-2 ring-[#60a5fa]")}>{l}</Link>
              ))}
            </div>
          </div>
        </div>
      </section>
      {stage && stage.tabs.length > 1 && (
        <nav aria-label={`${stage.label} screens`} className="border-b border-slate-200 bg-page">
          <ul className="mx-auto flex max-w-[1400px] gap-1 overflow-x-auto px-4 pt-3 sm:px-6">
            {stage.tabs.map(([t, l]) => {
              const href = `${base}/${t}`;
              const active = path.startsWith(href);
              return <li key={t}><Link href={href} aria-current={active ? "page" : undefined}
                className={cx("-mb-px inline-block whitespace-nowrap border-b-2 px-3 py-2 text-sm", active ? "border-brand font-semibold text-slate-900" : "border-transparent text-slate-600 hover:text-slate-900")}>{l}</Link></li>;
            })}
          </ul>
        </nav>
      )}
      <div className="mx-auto max-w-[1400px] px-4 py-6 sm:px-6">{children}</div>
    </EngagementCtx.Provider>
  );
}
