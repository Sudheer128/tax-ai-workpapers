"use client";
import { useState } from "react";
import Link from "next/link";
import type { Completeness, DocumentSummary, Engagement, ShareLinkOut } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Input, KeyValues, Loading, Select, Stat, fmtDateTime } from "@/components/ui";
import { DOC_TYPE_LABEL } from "@/lib/options";

export default function Overview() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const base = `/app/engagements/${e.id}`;
  const comp = useQuery<Completeness>(() => api.workpapers.completeness(e.id), [e.id]);
  const summary = useQuery<DocumentSummary>(() => api.documents.summary(e.id), [e.id]);

  return (
    <div className="grid gap-5 xl:grid-cols-[3fr_2fr]">
      <div className="space-y-5">
        <Card title="Evidence completeness (F-025)" actions={<span className="text-xs text-slate-600">The score cannot hide critical gaps: they are always listed.</span>}>
          {comp.loading ? <Loading /> : comp.error ? <ErrorBox error={comp.error} /> : comp.data && <CompletenessView c={comp.data} base={base} />}
        </Card>
        <Card title="Documents">
          {summary.loading ? <Loading /> : summary.error ? <ErrorBox error={summary.error} /> : summary.data && <SummaryView s={summary.data} base={base} />}
        </Card>
      </div>
      <div className="space-y-5">
        {can("write") && <RollForward />}
        {can("write") && <ShareLinks />}
        <Card title="Quick links">
          <ul className="grid grid-cols-2 gap-2 text-sm">
            {[["documents", "Upload documents"], ["review", "Review low-confidence values"], ["reconciliations", "Run reconciliations"], ["exceptions", "Work exceptions"], ["workpapers", "Generate workpaper"], ["copilot", "Ask your documents"]].map(([s, l]) =>
              <li key={s}><Link className="block rounded border border-slate-200 px-3 py-2 hover:border-brand" href={`${base}/${s}`}>{l}</Link></li>)}
          </ul>
        </Card>
      </div>
    </div>
  );
}

function CompletenessView({ c, base }: { c: Completeness; base: string }) {
  const k = c.components;
  const gaps = k.critical_gaps ?? [];
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-4">
        <div className="relative h-20 w-20" role="img" aria-label={`Completeness ${Math.round(c.score)} percent`}>
          <svg viewBox="0 0 36 36" className="h-20 w-20 -rotate-90"><circle cx="18" cy="18" r="15.9" fill="none" stroke="#e2e8f0" strokeWidth="3.5" /><circle cx="18" cy="18" r="15.9" fill="none" stroke={gaps.length ? "#b91c1c" : "var(--brand)"} strokeWidth="3.5" strokeDasharray={`${Math.max(0, Math.min(100, c.score))} 100`} pathLength={100} /></svg>
          <span className="num absolute inset-0 flex items-center justify-center text-lg font-semibold">{Math.round(c.score)}%</span>
        </div>
        <div className="grid flex-1 grid-cols-2 gap-2 sm:grid-cols-4">
          <Stat label="Matched" value={k.matched} href={`${base}/reconciliations`} tone="green" />
          <Stat label="Reviewed" value={k.reviewed} href={`${base}/review?status=reviewed`} />
          <Stat label="Unreviewed" value={k.unreviewed} href={`${base}/review`} tone={k.unreviewed ? "amber" : undefined} />
          <Stat label="Missing" value={k.missing} href={`${base}/checklist`} tone={k.missing ? "red" : undefined} />
        </div>
      </div>
      <div>
        <h3 className="text-sm font-semibold text-slate-900">Critical gaps ({gaps.length})</h3>
        {gaps.length === 0 ? <p className="text-sm text-emerald-800">No critical gaps.</p> : (
          <ul className="mt-1 space-y-1">
            {gaps.map((g, i) => {
              const text = typeof g === "string" ? g : g.label ?? g.message ?? JSON.stringify(g);
              const href = typeof g === "object" && g.ref_type === "exception" ? `${base}/exceptions?focus=${g.ref_id}` : typeof g === "object" && g.ref_type === "field" ? `${base}/review` : null;
              return <li key={i} className="flex items-start gap-2 rounded border border-red-200 bg-red-50 px-2 py-1 text-sm text-red-900"><span aria-hidden="true">●</span>{href ? <Link href={href} className="underline">{text}</Link> : text}</li>;
            })}
          </ul>
        )}
      </div>
    </div>
  );
}

function SummaryView({ s, base }: { s: DocumentSummary; base: string }) {
  const byType = (s.by_type ?? {}) as Record<string, number>;
  const byStatus = (s.by_status ?? {}) as Record<string, number>;
  const rest = Object.fromEntries(Object.entries(s).filter(([k]) => !["by_type", "by_status"].includes(k)));
  return (
    <div className="space-y-3">
      {Object.keys(byStatus).length > 0 && <div className="flex flex-wrap gap-2">{Object.entries(byStatus).map(([k, v]) => <Link key={k} href={`${base}/documents?status=${k}`}><Badge tone={k === "failed" || k === "rejected" ? "red" : k === "needs_review" ? "amber" : k === "ready" ? "green" : "slate"}>{k.replace(/_/g, " ")}: <span className="num">{v}</span></Badge></Link>)}</div>}
      {Object.keys(byType).length > 0 && <div className="flex flex-wrap gap-2">{Object.entries(byType).map(([k, v]) => <Link key={k} href={`${base}/documents?type=${k}`}><Badge tone="blue">{DOC_TYPE_LABEL[k] ?? k}: <span className="num">{v}</span></Badge></Link>)}</div>}
      <KeyValues data={rest} />
    </div>
  );
}

function RollForward() {
  const { engagement: e, reload } = useEngagement();
  const all = useQuery<Engagement[]>(() => api.engagements.list(e.client_id), [e.client_id]);
  const [from, setFrom] = useState(e.prior_engagement_id ?? "");
  const [result, setResult] = useState<unknown>(null);
  const act = useAction(async () => { setResult(await api.workpapers.rollForward(e.id, from)); await reload(); });
  const options = (all.data ?? []).filter((x) => x.id !== e.id && x.financial_year < e.financial_year);
  return (
    <Card title="Roll forward from last year (F-026)">
      <p className="mb-3 text-sm text-slate-700">Carries schedules, mappings and notes into this year as <strong>stale drafts</strong>. Old values stay marked stale until verified against current-year evidence.</p>
      <div className="flex flex-wrap gap-2">
        <label className="flex-1"><span className="sr-only">Prior engagement</span>
          <Select value={from} onChange={(ev) => setFrom(ev.target.value)}><option value="">Choose prior-year engagement…</option>{options.map((o) => <option key={o.id} value={o.id}>{o.name} ({o.financial_year})</option>)}</Select>
        </label>
        <Button onClick={() => act.run()} busy={act.busy} disabled={!from}>Roll forward</Button>
      </div>
      <div className="mt-2"><ErrorBox error={act.error} /></div>
      {result !== null && <div className="mt-3 rounded bg-violet-50 p-2 text-sm text-violet-900">Rolled forward. Carried items are labelled <Badge tone="violet">stale</Badge> until verified. {typeof result === "object" && result && <KeyValues data={result as Record<string, unknown>} />}</div>}
    </Card>
  );
}

function ShareLinks() {
  const { engagement: e } = useEngagement();
  const [hours, setHours] = useState(72);
  const [links, setLinks] = useState<(ShareLinkOut & { revoked?: boolean })[]>([]);
  const create = useAction(async () => { const l = await api.platform.createShareLink(e.id, hours); setLinks((p) => [l, ...p]); });
  const revoke = useAction(async (id: string) => { await api.platform.revokeShareLink(id); setLinks((p) => p.map((l) => (l.id === id ? { ...l, revoked: true } : l))); });
  const origin = typeof window !== "undefined" ? window.location.origin : "";
  return (
    <Card title="Share a redacted summary (F-060)">
      <p className="mb-3 text-sm text-slate-700">Creates a read-only exception summary with personal identifiers redacted. Links expire and can be revoked. Only share with explicit client permission.</p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-sm">Expires after (hours)
          <Input type="number" min={1} max={720} value={hours} onChange={(ev) => setHours(Number(ev.target.value))} className="mt-1 w-28" />
        </label>
        <Button onClick={() => create.run()} busy={create.busy}>Create link</Button>
      </div>
      <div className="mt-2"><ErrorBox error={create.error ?? revoke.error} /></div>
      {links.length > 0 && (
        <ul className="mt-3 space-y-2">
          {links.map((l) => {
            const url = l.url ?? `${origin}/share/${l.token}`;
            return (
              <li key={l.id} className="rounded border border-slate-200 p-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <code className="flex-1 break-all text-xs">{url}</code>
                  {l.revoked ? <Badge tone="red">revoked</Badge> : <>
                    <Button size="sm" variant="secondary" onClick={() => navigator.clipboard?.writeText(url)}>Copy</Button>
                    <Button size="sm" variant="danger" onClick={() => revoke.run(l.id)}>Revoke</Button>
                  </>}
                </div>
                <p className="text-xs text-slate-600">Expires {fmtDateTime(l.expires_at)}</p>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
