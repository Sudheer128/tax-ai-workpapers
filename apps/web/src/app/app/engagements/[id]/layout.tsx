"use client";
import { use, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { Client, Completeness, Engagement } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { EngagementCtx } from "@/lib/engagement";
import { TaxLawBadge } from "@/components/app-bits";
import { Badge, ErrorBox, Loading, StatusChip, cx, humanize } from "@/components/ui";

const TABS: [string, string][] = [
  ["", "Overview"], ["documents", "Documents"], ["review", "Review queue"], ["transactions", "Transactions"],
  ["reconciliations", "Reconciliations"], ["exceptions", "Exceptions"], ["workpapers", "Workpapers"], ["checklist", "Checklist & requests"],
  ["tasks", "Tasks"], ["copilot", "Copilot"], ["coding", "Coding"], ["schedules", "GST / TDS"], ["scenarios", "Scenarios"],
  ["consolidation", "Consolidation"], ["integrations", "Import / export"],
];

export default function EngagementLayout({ children, params }: { children: ReactNode; params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const path = usePathname();
  const eng = useQuery<Engagement>(() => api.engagements.get(id), [id]);
  const clients = useQuery<Client[]>(() => api.clients.list(), []);
  const comp = useQuery<Completeness>(() => api.workpapers.completeness(id), [id]);

  if (eng.loading && !eng.data) return <Loading />;
  if (eng.error) return <ErrorBox error={eng.error} title="Could not open engagement" />;
  const e = eng.data!;
  const base = `/app/engagements/${id}`;
  const client = clients.data?.find((c) => c.id === e.client_id);
  const score = comp.data?.score;
  const gaps = comp.data?.components.critical_gaps?.length ?? 0;

  return (
    <EngagementCtx.Provider value={{ engagement: e, reload: eng.reload }}>
      <div className="mb-4">
        <nav aria-label="Breadcrumb" className="text-xs text-slate-600"><Link href="/app/engagements" className="hover:underline">Engagements</Link>{client && <> / <Link className="hover:underline" href={`/app/clients/${client.id}`}>{client.name}</Link></>}</nav>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <h1 className="text-xl font-semibold text-slate-900">{e.name}</h1>
          <Badge>FY {e.financial_year}</Badge>
          <TaxLawBadge law={e.tax_law} />
          <Badge>{humanize(e.engagement_type)}</Badge>
          <Badge>{e.jurisdiction}</Badge>
          <StatusChip status={e.status} />
          {score !== undefined && (
            <Link href={base} className="ml-auto" title="Evidence completeness — open components">
              <Badge tone={gaps ? "red" : score >= 90 ? "green" : "amber"}>Completeness <span className="num">{Math.round(score)}%</span>{gaps ? ` · ${gaps} critical gap${gaps > 1 ? "s" : ""}` : ""}</Badge>
            </Link>
          )}
        </div>
      </div>
      <nav aria-label="Engagement sections" className="-mx-4 mb-5 overflow-x-auto border-b border-slate-200 px-4">
        <ul className="flex min-w-max gap-1">
          {TABS.map(([seg, label]) => {
            const href = seg ? `${base}/${seg}` : base;
            const active = seg ? path.startsWith(href) : path === base;
            return <li key={seg}><Link href={href} aria-current={active ? "page" : undefined}
              className={cx("-mb-px inline-block border-b-2 px-3 py-2 text-sm", active ? "border-brand font-semibold text-slate-900" : "border-transparent text-slate-600 hover:text-slate-900")}>{label}</Link></li>;
          })}
        </ul>
      </nav>
      {children}
    </EngagementCtx.Provider>
  );
}
