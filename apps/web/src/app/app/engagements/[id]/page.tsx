"use client";
import { useState } from "react";
import Link from "next/link";
import type { Completeness, DocumentSummary, Engagement, RollForwardOut, ShareLink } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Input, Loading, Select, Stat, Toggle, fmtDateTime, humanize } from "@/components/ui";
import { DOC_TYPE_LABEL } from "@/lib/options";
import { WorkBoard } from "@/components/work-board";

export default function Overview() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const base = `/app/engagements/${e.id}`;
  const comp = useQuery<Completeness>(() => api.workpapers.completeness(e.id), [e.id]);
  const summary = useQuery<DocumentSummary>(() => api.documents.summary(e.id), [e.id]);

  return (
    <div className="space-y-8">
    <WorkBoard eid={e.id} />
    <h2 className="sr-only">Details</h2>
    <div className="grid gap-5 xl:grid-cols-[3fr_2fr]">
      <div className="space-y-5">
        <Card title="Evidence completeness" actions={<span className="text-xs text-slate-600">The score cannot hide critical gaps: they are always listed.</span>}>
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
    </div>
  );
}

function CompletenessView({ c, base }: { c: Completeness; base: string }) {
  const k = c.components;
  const gaps = k.critical_gaps;
  const open = k.open_exceptions;
  const openCount = open.critical + open.high + open.medium + open.low;
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-4">
        <div className="relative h-20 w-20" role="img" aria-label={`Completeness ${Math.round(c.score)} percent`}>
          <svg viewBox="0 0 36 36" className="h-20 w-20 -rotate-90"><circle cx="18" cy="18" r="15.9" fill="none" stroke="var(--color-slate-200)" strokeWidth="3.5" /><circle cx="18" cy="18" r="15.9" fill="none" stroke={gaps.length ? "#b91c1c" : "var(--brand)"} strokeWidth="3.5" strokeDasharray={`${Math.max(0, Math.min(100, c.score))} 100`} pathLength={100} /></svg>
          <span className="num absolute inset-0 flex items-center justify-center text-lg font-semibold">{Math.round(c.score)}%</span>
        </div>
        <div className="grid flex-1 grid-cols-2 gap-2 sm:grid-cols-4">
          <Stat label="Matched %" value={k.matched} href={`${base}/reconciliations`} tone="green" />
          <Stat label="Reviewed" value={k.reviewed} href={`${base}/review`} hint={`${k.auto_accepted} auto-accepted`} />
          <Stat label="Unreviewed" value={k.unreviewed} href={`${base}/review`} tone={k.unreviewed ? "amber" : undefined} />
          <Stat label="Missing docs" value={k.missing.length} href={`${base}/checklist`} tone={k.missing.length ? "red" : undefined} />
        </div>
      </div>
      <p className="text-sm text-slate-700">{c.explanation}{c.capped && <> Capped at {c.cap} (raw {c.raw_score}) because of critical gaps.</>}</p>
      <div className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
        {(Object.keys(k.subscores) as (keyof typeof k.subscores)[]).map((s) => <div key={s} className="rounded border border-slate-200 px-2 py-1"><span className="text-slate-600">{humanize(s)}</span> <span className="num font-medium">{Math.round(k.subscores[s] * 100)}%</span> <span className="text-xs text-slate-500">× {k.weights[s]}</span></div>)}
      </div>
      <p className="text-sm"><Link className="underline" href={`${base}/exceptions`}>{openCount} open exceptions</Link> ({open.critical} critical · {open.high} high · {open.medium} medium · {open.low} low) · {k.resolved_exceptions} resolved{k.stale_rollforward ? ` · ${k.stale_rollforward} stale roll-forward items` : ""}</p>
      <div>
        <h3 className="text-sm font-semibold text-slate-900">Critical gaps ({gaps.length})</h3>
        {gaps.length === 0 ? <p className="text-sm text-emerald-800">No critical gaps.</p> : (
          <ul className="mt-1 space-y-1">
            {gaps.map((g, i) => {
              const href = g.type.includes("exception") ? `${base}/exceptions` : g.type.includes("field") ? `${base}/review` : g.type.includes("document") ? `${base}/checklist` : null;
              return <li key={i} className="flex items-start gap-2 rounded border border-red-200 bg-red-50 px-2 py-1 text-sm text-red-900"><span aria-hidden="true">●</span><span><strong>{humanize(g.type)}:</strong> {href ? <Link href={href} className="underline">{g.detail}</Link> : g.detail}</span></li>;
            })}
          </ul>
        )}
      </div>
    </div>
  );
}

function SummaryView({ s, base }: { s: DocumentSummary; base: string }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-slate-700"><span className="num font-semibold">{s.total}</span> documents · <Link className="underline" href={`${base}/review`}>{s.fields_needing_review} fields need review</Link> ({s.critical_fields_needing_review} critical) · {s.anomaly_hints} informational hints</p>
      {Object.keys(s.by_status).length > 0 && <div className="flex flex-wrap gap-2">{Object.entries(s.by_status).map(([k, v]) => <Link key={k} href={`${base}/documents?status=${k}`}><Badge tone={k === "failed" || k === "rejected" ? "red" : k === "needs_review" ? "amber" : k === "ready" ? "green" : "slate"}>{k.replace(/_/g, " ")}: <span className="num">{v}</span></Badge></Link>)}</div>}
      {Object.keys(s.by_type).length > 0 && <div className="flex flex-wrap gap-2">{Object.entries(s.by_type).map(([k, v]) => <Link key={k} href={`${base}/documents?type=${k}`}><Badge tone="blue">{DOC_TYPE_LABEL[k] ?? humanize(k)}: <span className="num">{v}</span></Badge></Link>)}</div>}
      {(s.duplicates.length > 0 || s.versions.length > 0) && <p className="text-sm text-violet-900">{s.duplicates.length} duplicates · {s.versions.length} newer versions detected — <Link className="underline" href={`${base}/documents`}>resolve in Documents</Link></p>}
      {s.quality_flags.length > 0 && (
        <ul className="space-y-1 text-sm">
          {s.quality_flags.map((q) => <li key={q.document_id} className="rounded border border-amber-200 bg-amber-50 px-2 py-1 text-amber-950"><Link className="font-medium underline" href={`${base}/documents?doc=${q.document_id}`}>{q.name}</Link>: {q.flags.join("; ")}</li>)}
        </ul>
      )}
    </div>
  );
}

function RollForward() {
  const { engagement: e, reload } = useEngagement();
  const all = useQuery<Engagement[]>(() => api.engagements.list(e.client_id), [e.client_id]);
  const [from, setFrom] = useState(e.prior_engagement_id ?? "");
  const [result, setResult] = useState<RollForwardOut | null>(null);
  const act = useAction(async () => { setResult(await api.workpapers.rollForward(e.id, from)); await reload(); });
  const options = (all.data ?? []).filter((x) => x.id !== e.id && x.financial_year < e.financial_year);
  return (
    <Card title="Roll forward from last year">
      <p className="mb-3 text-sm text-slate-700">Carries schedules, mappings and notes into this year as <strong>stale drafts</strong>. Old values stay marked stale until verified against current-year evidence.</p>
      <div className="flex flex-wrap gap-2">
        <label className="flex-1"><span className="sr-only">Prior engagement</span>
          <Select value={from} onChange={(ev) => setFrom(ev.target.value)}><option value="">Choose prior-year engagement…</option>{options.map((o) => <option key={o.id} value={o.id}>{o.name} ({o.financial_year})</option>)}</Select>
        </label>
        <Button onClick={() => act.run()} busy={act.busy} disabled={!from}>Roll forward</Button>
      </div>
      <div className="mt-2"><ErrorBox error={act.error} /></div>
      {result && (
        <div className="mt-3 rounded bg-violet-50 p-2 text-sm text-violet-900">
          Rolled forward: {Object.entries(result.created).map(([k, v]) => `${v} ${humanize(k)}${v === 1 ? "" : "s"}`).join(", ") || "nothing new"}.
          Carried items are labelled <Badge tone="violet">stale</Badge> until verified in <Link className="underline" href={`/app/engagements/${e.id}/workpapers`}>Workpapers</Link>.
        </div>
      )}
    </Card>
  );
}

function ShareLinks() {
  const { engagement: e } = useEngagement();
  const [hours, setHours] = useState(72);
  const [reasons, setReasons] = useState(false);
  const links = useQuery<ShareLink[]>(() => api.platform.shareLinks(e.id), [e.id]);
  const [fresh, setFresh] = useState<Record<string, string>>({});
  const create = useAction(async () => {
    const l = await api.platform.createShareLink({ engagement_id: e.id, expires_hours: hours, include_reasons: reasons });
    if (l.url) setFresh((p) => ({ ...p, [l.id]: l.url! }));
    await links.reload();
  });
  const revoke = useAction(async (id: string) => { await api.platform.revokeShareLink(id); await links.reload(); });
  return (
    <Card title="Share a redacted summary">
      <p className="mb-3 text-sm text-slate-700">Creates a read-only exception summary with personal identifiers redacted. Links expire and can be revoked. Only share with explicit client permission.</p>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">Expires after (hours)
          <Input type="number" min={1} max={720} value={hours} onChange={(ev) => setHours(Number(ev.target.value))} className="mt-1 w-28" />
        </label>
        <Toggle checked={reasons} onChange={setReasons} label="Include resolution reasons" />
        <Button onClick={() => create.run()} busy={create.busy}>Create link</Button>
      </div>
      <div className="mt-2"><ErrorBox error={create.error ?? revoke.error ?? links.error} /></div>
      {(links.data ?? []).length > 0 && (
        <ul className="mt-3 space-y-2">
          {(links.data ?? []).map((l) => {
            const url = fresh[l.id];
            return (
              <li key={l.id} className="rounded border border-slate-200 p-2 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  {url ? <code className="flex-1 break-all text-xs">{url}</code> : <span className="flex-1 text-xs text-slate-600">Link created {fmtDateTime(l.created_at)} (the URL is shown only once, when created)</span>}
                  {!l.active ? <Badge tone="red">{l.revoked ? "revoked" : "expired"}</Badge> : <>
                    {url && <Button size="sm" variant="secondary" onClick={() => navigator.clipboard?.writeText(url)}>Copy</Button>}
                    <Button size="sm" variant="danger" onClick={() => revoke.run(l.id)}>Revoke</Button>
                  </>}
                </div>
                <p className="text-xs text-slate-600">Expires {fmtDateTime(l.expires_at)}{l.scope.include_reasons ? " · includes reasons" : ""}</p>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );

}
