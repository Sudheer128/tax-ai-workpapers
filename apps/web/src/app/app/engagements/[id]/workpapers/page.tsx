"use client";
import { useState } from "react";
import Link from "next/link";
import type { EngagementTemplate, ReproduceOut, RollForwardState, Template, Workpaper } from "@taxai/shared-ts";
import { ApiError, api, saveDownload } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { CommentThread, memberName, useMembers } from "@/components/comments";
import { ApprovalBanner, Badge, Button, Card, Empty, ErrorBox, Input, Loading, Select, fmtDateTime, humanize } from "@/components/ui";

export default function Workpapers() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  // Suitable and ready templates come first; the rest say which documents they still need.
  const templates = useQuery<EngagementTemplate[]>(() => api.workpapers.engagementTemplates(e.id), [e.id]);
  const [tpl, setTpl] = useState("");
  const chosen = templates.data?.find((t) => t.code === (tpl || templates.data?.[0]?.code));
  const wps = useQuery<Workpaper[]>(() => api.workpapers.list(e.id), [e.id]);
  const [blocked, setBlocked] = useState<string[] | null>(null);
  const base = `/app/engagements/${e.id}`;
  const gen = useAction(async () => {
    setBlocked(null);
    try {
      const w = await api.workpapers.generate(e.id, chosen?.code || "");
      wps.setData((p) => [w, ...(p ?? [])]);
    } catch (x) {
      if (x instanceof ApiError && x.status === 409) { setBlocked(x.reasons.length ? x.reasons : [x.message]); return; }
      throw x;
    }
  });
  const sorted = [...(wps.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));

  return (
    <div className="space-y-5">
      {can("write") && (
        <Card title="Generate workpaper">
          <div className="flex flex-wrap items-end gap-2">
            <label className="min-w-64 flex-1 text-sm">Template
              <Select className="mt-1" value={tpl} onChange={(ev) => setTpl(ev.target.value)}>
                {(templates.data ?? []).map((t) => <option key={t.code} value={t.code}>{t.name} · v{t.version}{t.source === "marketplace" ? " (marketplace)" : ""}{!t.ready ? " — needs documents" : !t.applies ? " — other engagement type" : ""}</option>)}
              </Select>
            </label>
            <Button onClick={() => gen.run()} busy={gen.busy} disabled={!chosen?.ready}>Generate Excel + PDF binder</Button>
            <Link href="/app/settings/templates" className="text-sm text-brand underline">Build a template</Link>
          </div>
          {chosen && !chosen.ready && <p className="mt-2 text-sm text-amber-900">This workpaper would be empty here. Upload: {chosen.missing.join(", ")}.</p>}
          {chosen?.ready && chosen.empty_sections.length > 0 && <p className="mt-2 text-xs text-slate-600">Sections with no data yet: {chosen.empty_sections.join(", ")} (needs {chosen.missing.join(", ")}).</p>}
          {chosen && !chosen.applies && <p className="mt-1 text-xs text-slate-600">Made for {chosen.engagement_types.map(humanize).join(", ")} engagements; this one is {humanize(e.engagement_type)}.</p>}
          <ErrorBox error={templates.error ?? gen.error} />
          {blocked && (
            <div role="alert" className="mt-3 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
              <p className="font-semibold">Export blocked — resolve these first:</p>
              <ul className="mt-1 list-disc pl-5">{blocked.map((r, i) => <li key={i}>{r}</li>)}</ul>
              <p className="mt-2 flex gap-3"><Link className="font-medium underline" href={`${base}/review`}>Open review queue</Link><Link className="font-medium underline" href={`${base}/exceptions`}>Open exceptions</Link></p>
            </div>
          )}
        </Card>
      )}
      {wps.loading && !wps.data ? <Loading /> : wps.error ? <ErrorBox error={wps.error} /> : sorted.length === 0 ? <Empty title="No workpapers yet">Generate one once documents are processed and critical items reviewed.</Empty> :
        sorted.map((w) => <WorkpaperCard key={w.id} w={w} template={templates.data?.find((t) => t.code === w.template_code)} onChange={(n) => wps.setData((p) => (p ?? []).map((x) => (x.id === n.id ? { ...x, ...n } : x)))} />)}
      <CarriedForward />
    </div>
  );
}

function WorkpaperCard({ w, template, onChange }: { w: Workpaper; template?: Template; onChange: (w: Workpaper) => void }) {
  const { engagement: e } = useEngagement();
  const { me, can } = useSession();
  const members = useMembers();
  const [rejReason, setRejReason] = useState("");
  const [showReject, setShowReject] = useState(false);
  const [repro, setRepro] = useState<ReproduceOut | null>(null);
  const label = w.label;
  const dl = useAction(async (kind: "xlsx" | "binder" | "csv") => {
    const d = kind === "xlsx" ? await api.workpapers.xlsx(w.id) : kind === "binder" ? await api.workpapers.binder(w.id) : await api.workpapers.exceptionsCsv(w.id);
    saveDownload(d, `${w.template_code}-v${w.version}-${label}.${kind === "xlsx" ? "xlsx" : kind === "binder" ? "pdf" : "csv"}`);
  });
  const submit = useAction(async () => onChange(await api.workpapers.submit(w.id)));
  const approve = useAction(async () => onChange(await api.workpapers.approve(w.id)));
  const reject = useAction(async () => { onChange(await api.workpapers.reject(w.id, rejReason)); setShowReject(false); setRejReason(""); });
  const reproduce = useAction(async () => setRepro(await api.workpapers.reproduce(w.id)));
  const fourEyes = me.firm.settings.four_eyes !== false;
  const isAuthor = w.prepared_by === me.user.id;
  const selfBlocked = fourEyes && isAuthor;
  const m = w.manifest;
  const lastReject = [...w.reviews].reverse().find((r) => r.action === "rejected");

  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{template?.name ?? humanize(w.template_code)} <Badge>template v{w.template_version}</Badge> <Badge tone="blue">workpaper v{w.version}</Badge></span>}
      actions={<span className="text-xs text-slate-600">Generated {fmtDateTime(w.created_at)}</span>}>
      <div className="space-y-4" data-testid="workpaper-card" data-status={w.status}>
        <ApprovalBanner status={w.status}
          detail={w.status === "approved" ? `by ${memberName(members.data, w.approved_by)} on ${fmtDateTime(w.approved_at)}` : w.status === "in_review" ? `submitted ${fmtDateTime(w.submitted_at)} by ${memberName(members.data, w.prepared_by)}` : w.status === "rejected" ? `Returned by ${memberName(members.data, lastReject?.actor_id)}${lastReject?.reason ? `: ${lastReject.reason}` : ""}` : `prepared by ${memberName(members.data, w.prepared_by)}`} />

        <div className="flex flex-wrap gap-2">
          <Button onClick={() => dl.run("xlsx")} busy={dl.busy}>Excel workpaper ({label})</Button>
          <Button variant="secondary" onClick={() => dl.run("binder")} busy={dl.busy}>PDF binder ({label})</Button>
          <Button variant="secondary" onClick={() => dl.run("csv")} busy={dl.busy}>Exceptions CSV</Button>
          <Button variant="ghost" onClick={() => reproduce.run()} busy={reproduce.busy} title="Regenerate from the frozen manifest and compare hashes">Reproduce</Button>
        </div>
        <ErrorBox error={dl.error ?? reproduce.error} />
        {repro && (
          <div role="status" className={`rounded border p-2 text-sm ${repro.reproduced ? "border-emerald-300 bg-emerald-50 text-emerald-900" : "border-red-300 bg-red-50 text-red-900"}`}>
            <strong>{repro.reproduced ? "Reproduced exactly." : "Reproduction differs."}</strong>
            <span className="ml-2 font-mono text-xs">content {repro.content_hash.expected.slice(0, 12)} → {repro.content_hash.actual.slice(0, 12)} · inputs {repro.input_hash.match ? "unchanged" : "changed"} · formulas {repro.verification.ok ? `verified (${repro.verification.formulas_checked})` : "FAILED"}</span>
            {repro.live_inputs_changed_since_generation && <p className="text-xs">The engagement's live data has changed since this version was generated; generate a new version to include it.</p>}
          </div>
        )}

        {/* Maker-checker (F-039) */}
        <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
          {can("write") && (w.status === "prepared" || w.status === "draft" || w.status === "rejected") && <Button variant="secondary" onClick={() => submit.run()} busy={submit.busy}>Submit for review</Button>}
          {can("approve") && w.status === "in_review" && (
            <>
              <Button variant="success" onClick={() => approve.run()} busy={approve.busy} title={selfBlocked ? "Four-eyes is on: the preparer cannot approve their own workpaper" : undefined}>Approve</Button>
              <Button variant="secondary" onClick={() => setShowReject(!showReject)} aria-expanded={showReject}>Return to preparer…</Button>
              {selfBlocked && <span className="text-xs text-slate-700">Four-eyes is on: another reviewer must approve your own work.</span>}
            </>
          )}
          {!can("approve") && w.status === "in_review" && <span className="text-sm text-slate-700">Waiting for a reviewer.</span>}
        </div>
        {showReject && (
          <form className="flex flex-wrap items-end gap-2" onSubmit={(ev) => { ev.preventDefault(); void reject.run(); }}>
            <label className="min-w-64 flex-1 text-sm">Reason<Input className="mt-1" value={rejReason} onChange={(ev) => setRejReason(ev.target.value)} /></label>
            <Button type="submit" variant="danger" busy={reject.busy} disabled={!rejReason.trim()}>Return</Button>
          </form>
        )}
        <ErrorBox error={submit.error ?? approve.error ?? reject.error} />

        <details className="rounded border border-slate-200 p-2 text-sm">
          <summary className="cursor-pointer font-medium">Frozen versions (manifest) · formulas {m.verification.ok ? "verified" : "FAILED"}</summary>
          <dl className="mt-2 grid gap-x-6 gap-y-1 text-xs sm:grid-cols-2">
            <div><dt className="text-slate-600">Template</dt><dd className="font-mono">{m.template.code} v{m.template.version} ({m.template.source})</dd></div>
            <div><dt className="text-slate-600">Engine</dt><dd className="font-mono">{m.engine_version}</dd></div>
            <div><dt className="text-slate-600">Tax year / law</dt><dd>{m.tax_year} · {m.tax_law}</dd></div>
            <div><dt className="text-slate-600">Parsers</dt><dd className="font-mono">{m.frozen.parser_versions.join(", ") || "—"}</dd></div>
            <div><dt className="text-slate-600">Rule packs</dt><dd className="font-mono">{m.frozen.rule_packs.join(", ") || "—"}</dd></div>
            <div><dt className="text-slate-600">Reconciliation runs</dt><dd>{m.frozen.recon_runs.map((r) => humanize(r.kind)).join(", ") || "—"}</dd></div>
            <div><dt className="text-slate-600">Source documents</dt><dd>{m.frozen.documents.length} (by SHA-256)</dd></div>
            <div><dt className="text-slate-600">Formula check</dt><dd>{m.verification.checker}: {m.verification.formulas_checked} formulas, {m.verification.assertions_checked} assertions, {m.verification.errors.length} errors</dd></div>
            <div className="sm:col-span-2"><dt className="text-slate-600">Input hash</dt><dd className="break-all font-mono">{m.input_hash}</dd></div>
          </dl>
        </details>
        <CommentThread engagementId={e.id} refType="workpaper" refId={w.id} refVersion={String(w.version)} compact />
      </div>
    </Card>
  );
}

/** Items rolled forward from last year stay stale until someone verifies them against this year's evidence (F-026). */
function CarriedForward() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const q = useQuery<RollForwardState>(() => api.workpapers.rollForwardState(e.id), [e.id]);
  const verifyItem = useAction(async (id: string) => { await api.workpapers.verifyRollItem(id); await q.reload(); });
  const verifyNote = useAction(async (id: string) => { await api.workpapers.verifyNote(id); await q.reload(); });
  const d = q.data;
  if (!d || (d.items.length === 0 && d.notes.length === 0)) return q.error ? <ErrorBox error={q.error} /> : null;
  return (
    <Card title={`Carried forward from last year (${d.stale_count} stale)`}>
      <ul className="space-y-1 text-sm">
        {d.items.map((i) => (
          <li key={i.id} className="flex flex-wrap items-center gap-2 rounded border border-slate-200 px-2 py-1">
            <Badge tone={i.stale ? "violet" : "green"}>{i.stale ? "stale" : "verified"}</Badge>
            <span className="flex-1">{humanize(i.kind)} · <span className="font-mono text-xs">{i.key}</span></span>
            {i.stale && can("write") && <Button size="sm" variant="secondary" onClick={() => verifyItem.run(i.id)} busy={verifyItem.busy}>Mark verified</Button>}
          </li>
        ))}
        {d.notes.map((n) => (
          <li key={n.id} className="flex flex-wrap items-center gap-2 rounded border border-slate-200 px-2 py-1">
            <Badge tone={n.stale ? "violet" : "green"}>{n.stale ? "stale" : "verified"}</Badge>
            <span className="flex-1"><strong>{n.title}</strong> {n.body}</span>
            {n.stale && can("write") && <Button size="sm" variant="secondary" onClick={() => verifyNote.run(n.id)} busy={verifyNote.busy}>Mark verified</Button>}
          </li>
        ))}
      </ul>
      <ErrorBox error={verifyItem.error ?? verifyNote.error} />
    </Card>
  );
}
