"use client";
/** Small app-level pieces shared by several screens. */
import Link from "next/link";
import type { Client, Engagement, Kpi, Task } from "@taxai/shared-ts";
import { Badge, StatusChip, Table, td, fmtDate, humanize } from "./ui";

export function TaxLawBadge({ law }: { law: string }) {
  return <Badge tone={law === "ITA2025" ? "violet" : "blue"} title={law === "ITA2025" ? "Income-tax Act, 2025 — tax year from 1 Apr 2026" : "Income-tax Act, 1961"}>{law === "ITA2025" ? "IT Act 2025" : "IT Act 1961"}</Badge>;
}

export function EngagementTable({ items, clients }: { items: Engagement[]; clients?: Client[] }) {
  const name = (id: string) => clients?.find((c) => c.id === id)?.name ?? "—";
  return (
    <Table head={["Engagement", "Client", "Year", "Type", "Law", "Status", "Created"]} caption="Engagements">
      {items.map((e) => (
        <tr key={e.id} className="hover:bg-slate-50">
          <td className={td}><Link className="font-medium text-brand hover:underline" href={`/app/engagements/${e.id}`}>{e.name}</Link></td>
          <td className={td}>{clients ? <Link className="hover:underline" href={`/app/clients/${e.client_id}`}>{name(e.client_id)}</Link> : "—"}</td>
          <td className={`${td} num`}>{e.financial_year}</td>
          <td className={td}>{humanize(e.engagement_type)}</td>
          <td className={td}><TaxLawBadge law={e.tax_law} /></td>
          <td className={td}><StatusChip status={e.status} /></td>
          <td className={td}>{fmtDate(e.created_at)}</td>
        </tr>
      ))}
    </Table>
  );
}

export function isOverdue(t: Task): boolean {
  if (t.overdue !== undefined) return t.overdue;
  if (!t.due_date || t.status === "done") return false;
  return t.due_date < new Date().toISOString().slice(0, 10);
}

export function TaskTable({ items, memberName, onToggle }: { items: Task[]; memberName: (id: string | null) => string; onToggle?: (t: Task) => void }) {
  return (
    <Table head={["Task", "Assignee", "Due", "Status", ""]} caption="Tasks">
      {items.map((t) => (
        <tr key={t.id}>
          <td className={td}><Link className="hover:underline" href={`/app/engagements/${t.engagement_id}/tasks`}>{t.title}</Link>{t.ref_type && <span className="ml-1 text-xs text-slate-600">({humanize(t.ref_type)})</span>}</td>
          <td className={td}>{memberName(t.assignee_id)}</td>
          <td className={td}><span className={isOverdue(t) ? "font-semibold text-red-700" : ""}>{fmtDate(t.due_date)}{isOverdue(t) && " · overdue"}</span></td>
          <td className={td}><StatusChip status={t.status} /></td>
          <td className={td}>{onToggle && <button className="text-xs font-medium text-brand underline" onClick={() => onToggle(t)}>{t.status === "done" ? "Reopen" : "Mark done"}</button>}</td>
        </tr>
      ))}
    </Table>
  );
}

/** /kpis may return a list or an object; render both. */
export function normaliseKpis(k: Kpi[] | Record<string, unknown> | undefined): Kpi[] {
  if (!k) return [];
  if (Array.isArray(k)) return k;
  return Object.entries(k).map(([key, v]) => (v && typeof v === "object" && !Array.isArray(v) ? { key, name: humanize(key), ...(v as object) } as Kpi : { key, name: humanize(key), value: v as number | string | null }));
}
export function kpiValue(k: Kpi): string {
  const v = k.value;
  if (v === null || v === undefined) return "Not measured";
  if (typeof v === "number") return k.unit === "%" ? `${v}%` : k.unit ? `${v} ${k.unit}` : String(v);
  return String(v);
}
