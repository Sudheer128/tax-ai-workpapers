"use client";
/** Engagement work board (design E2): what is left in each stage, as cards that open the screen to do it. */
import Link from "next/link";
import { RECON_KINDS, formatINR, type Completeness, type DocumentSummary, type ReconException, type ReviewQueueItem, type Workpaper } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { cx, fmtDate, humanize } from "./ui";

type Tone = "green" | "amber" | "red" | "blue" | "slate";
const TAG: Record<Tone, string> = {
  green: "bg-emerald-100 text-emerald-800",
  amber: "bg-amber-100 text-amber-800",
  red: "bg-red-100 text-red-800",
  blue: "bg-blue-100 text-blue-800",
  slate: "bg-slate-200 text-slate-700",
};
type CardT = { kind: string; title: string; sub?: string; tone: Tone; href: string };
type Col = { name: string; state: string; tone: Tone; cards: CardT[] };
const SEV_ORDER: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);
const reconLabel = (k: string) => RECON_KINDS.find((r) => r.kind === k)?.label ?? humanize(k);

export function WorkBoard({ eid }: { eid: string }) {
  const base = `/app/engagements/${eid}`;
  const comp = useQuery<Completeness>(() => api.workpapers.completeness(eid), [eid]);
  const sum = useQuery<DocumentSummary>(() => api.documents.summary(eid), [eid]);
  const queue = useQuery<ReviewQueueItem[]>(() => api.review.queue(eid), [eid]);
  const exc = useQuery<ReconException[]>(() => api.recon.exceptions(eid, { status: "open" }), [eid]);
  const wps = useQuery<Workpaper[]>(() => api.workpapers.list(eid), [eid]);
  const loading = comp.loading || sum.loading || queue.loading || exc.loading || wps.loading;

  const docs = sum.data?.total ?? 0;
  const missing = comp.data?.components.missing ?? [];
  const failed = (sum.data?.by_status.failed ?? 0) + (sum.data?.by_status.rejected ?? 0);
  const fields = queue.data ?? [];
  const open = [...(exc.data ?? [])].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9) || b.amount_paise - a.amount_paise);
  const critical = open.filter((x) => x.severity === "critical").length;
  const latest = [...(wps.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at))[0];

  // Collect
  const collect: CardT[] = [];
  collect.push(docs
    ? { kind: "Documents", title: `${docs} document${docs === 1 ? "" : "s"} received`, sub: failed ? `${failed} could not be read` : "All read", tone: failed ? "amber" : "green", href: `${base}/documents` }
    : { kind: "Documents", title: "Upload the client's documents", sub: "PDF, Excel, CSV, JSON or photos", tone: "blue", href: `${base}/documents` });
  if (missing.length) collect.push({ kind: "Checklist", title: `${missing.length} item${missing.length === 1 ? "" : "s"} still missing`, sub: missing.slice(0, 2).map((m) => m.label).join(" · "), tone: "amber", href: `${base}/checklist` });

  // Review: group fields by document
  const byDoc = new Map<string, { name: string; n: number; crit: number; min: number }>();
  for (const f of fields) {
    const k = f.document.id;
    const cur = byDoc.get(k) ?? { name: f.document.generated_name || f.document.original_filename, n: 0, crit: 0, min: 1 };
    cur.n += 1; cur.crit += f.critical ? 1 : 0; cur.min = Math.min(cur.min, f.confidence);
    byDoc.set(k, cur);
  }
  const groups = [...byDoc.values()].sort((a, b) => a.min - b.min);
  const review: CardT[] = groups.slice(0, 3).map((g) => ({
    kind: g.crit ? "Critical" : "Fields", tone: g.crit ? "red" : "amber", href: `${base}/review`,
    title: g.name, sub: `${g.n} field${g.n === 1 ? "" : "s"} · lowest ${Math.round(g.min * 100)}% sure`,
  }));
  if (groups.length > 3) review.push({ kind: `${groups.length - 3} more`, title: "Other documents with fields to check", tone: "slate", href: `${base}/review` });
  if (!review.length) review.push({ kind: "Done", title: docs ? "Every extracted value is checked" : "Nothing to review yet", tone: docs ? "green" : "slate", href: `${base}/review` });

  // Reconcile
  const reconcile: CardT[] = open.slice(0, 2).map((x) => ({
    kind: x.severity, tone: x.severity === "critical" || x.severity === "high" ? "red" : "amber", href: `${base}/exceptions`,
    title: `${cap(humanize(x.kind))} · ${formatINR(x.amount_paise)}`,
    sub: [reconLabel(x.recon_kind), x.left_txn?.txn_date ? fmtDate(x.left_txn.txn_date) : null, x.overdue ? "overdue" : null].filter(Boolean).join(" · "),
  }));
  if (open.length > 2) {
    const rest = open.slice(2);
    const n = (s: string) => rest.filter((x) => x.severity === s).length;
    reconcile.push({ kind: `${rest.length} more`, title: "Other open exceptions", sub: ["critical", "high", "medium", "low"].filter((s) => n(s)).map((s) => `${n(s)} ${s}`).join(" · "), tone: "slate", href: `${base}/exceptions` });
  }
  if (!open.length) reconcile.push({ kind: "Clear", title: "No open exceptions", sub: "Run or re-run reconciliations after new uploads", tone: "green", href: `${base}/reconciliations` });

  // Deliver
  const blocked = critical > 0 || fields.some((f) => f.critical);
  const deliver: CardT[] = [];
  if (latest) deliver.push({ kind: `Workpaper v${latest.version}`, title: latest.status === "approved" ? "Approved — ready to file" : latest.status === "in_review" ? "Waiting for approval" : "Draft — submit for review", sub: cap(humanize(latest.template_code)), tone: latest.status === "approved" ? "green" : latest.status === "in_review" ? "blue" : "amber", href: `${base}/workpapers` });
  else deliver.push(blocked
    ? { kind: "Workpaper", title: "Generate Excel + PDF binder", sub: "Unlocks when critical items are closed", tone: "slate", href: `${base}/workpapers` }
    : { kind: "Workpaper", title: "Generate Excel + PDF binder", sub: "Everything critical is settled", tone: "blue", href: `${base}/workpapers` });
  deliver.push({ kind: "Schedules", title: "Tax schedules & ITR draft", sub: "Built from the confirmed figures", tone: "slate", href: `${base}/schedules` });

  const cols: Col[] = [
    { name: "Collect", state: !docs ? "Start" : missing.length ? `${missing.length} missing` : "Done", tone: !docs ? "slate" : missing.length ? "amber" : "green", cards: collect },
    { name: "Review", state: fields.length ? `${fields.length} left` : "Done", tone: fields.length ? "amber" : "green", cards: review },
    { name: "Reconcile", state: critical ? `${critical} critical` : open.length ? `${open.length} open` : "Clear", tone: critical ? "red" : open.length ? "amber" : "green", cards: reconcile },
    { name: "Deliver", state: latest?.status === "approved" ? "Approved" : latest?.status === "in_review" ? "In review" : blocked ? "Locked" : "Ready", tone: latest?.status === "approved" ? "green" : blocked ? "slate" : "blue", cards: deliver },
  ];

  return (
    <section aria-labelledby="board" className="flex flex-col gap-4">
      <h2 id="board" className="font-display text-xl font-bold">Work board</h2>
      <div className="grid grid-cols-1 items-start gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {cols.map((c) => (
          <div key={c.name} className="flex flex-col gap-2.5 rounded-2xl border border-slate-200 bg-slate-100 p-3">
            <div className="flex items-center justify-between px-1.5 py-1">
              <h3 className="font-display text-[15px] font-bold">{c.name}</h3>
              {!loading && <span className={cx("rounded-full px-2.5 py-0.5 text-xs font-bold", TAG[c.tone])}>{c.state}</span>}
            </div>
            {loading ? <div className="h-24 animate-pulse rounded-xl bg-white" /> : c.cards.map((k, i) => (
              <Link key={i} href={k.href} className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-white p-3.5 transition hover:border-brand">
                <span className={cx("self-start rounded-md px-2 py-0.5 text-[11px] font-bold uppercase tracking-wide", TAG[k.tone])}>{k.kind}</span>
                <span className="text-[15px] font-semibold leading-snug">{k.title}</span>
                {k.sub && <span className="text-[13px] text-slate-600">{k.sub}</span>}
              </Link>
            ))}
          </div>
        ))}
      </div>
    </section>
  );
}
