"use client";
import { useState } from "react";
import Link from "next/link";
import type { ReproduceOut, Template, Workpaper } from "@taxai/shared-ts";
import { ApiError, api, saveDownload } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { track } from "@/lib/analytics";
import { CommentThread, memberName, useMembers } from "@/components/comments";
import { ApprovalBanner, Badge, Button, Card, Empty, ErrorBox, Input, KeyValues, Loading, Select, fmtDateTime } from "@/components/ui";

export default function Workpapers() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const templates = useQuery<Template[]>(() => api.workpapers.templates(), []);
  const wps = useQuery<Workpaper[]>(() => api.workpapers.list(e.id), [e.id]);
  const [tpl, setTpl] = useState("");
  const [blocked, setBlocked] = useState<string[] | null>(null);
  const base = `/app/engagements/${e.id}`;
  const gen = useAction(async () => {
    setBlocked(null);
    try {
      const w = await api.workpapers.generate(e.id, tpl || templates.data?.[0]?.code || "");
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
        <Card title="Generate workpaper (F-023, F-027)">
          <div className="flex flex-wrap items-end gap-2">
            <label className="min-w-64 flex-1 text-sm">Template
              <Select className="mt-1" value={tpl} onChange={(ev) => setTpl(ev.target.value)}>
                {(templates.data ?? []).map((t) => <option key={t.code} value={t.code}>{t.name} · v{t.version}{t.source === "marketplace" ? " (marketplace)" : ""}</option>)}
              </Select>
            </label>
            <Button onClick={() => gen.run()} busy={gen.busy} disabled={!templates.data?.length}>Generate Excel + PDF binder</Button>
            <Link href="/app/settings/templates" className="text-sm text-brand underline">Build a template</Link>
          </div>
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
        sorted.map((w) => <WorkpaperCard key={w.id} w={w} onChange={(n) => wps.setData((p) => (p ?? []).map((x) => (x.id === n.id ? { ...x, ...n } : x)))} />)}
    </div>
  );
}

function WorkpaperCard({ w, onChange }: { w: Workpaper; onChange: (w: Workpaper) => void }) {
  const { engagement: e } = useEngagement();
  const { me, can } = useSession();
  const members = useMembers();
  const [rejReason, setRejReason] = useState("");
  const [showReject, setShowReject] = useState(false);
  const [repro, setRepro] = useState<ReproduceOut | null>(null);
  const label = w.status === "approved" ? "APPROVED" : "DRAFT";
  const dl = useAction(async (kind: "xlsx" | "binder" | "csv") => {
    const d = kind === "xlsx" ? await api.workpapers.xlsx(w.id) : kind === "binder" ? await api.workpapers.binder(w.id) : await api.workpapers.exceptionsCsv(w.id);
    saveDownload(d, `${w.template_code}-v${w.version}-${label}.${kind === "xlsx" ? "xlsx" : kind === "binder" ? "pdf" : "csv"}`);
    track("export", { kind, status: w.status });
  });
  const submit = useAction(async () => onChange(await api.workpapers.submit(w.id)));
  const approve = useAction(async () => onChange(await api.workpapers.approve(w.id)));
  const reject = useAction(async () => { onChange(await api.workpapers.reject(w.id, rejReason)); setShowReject(false); setRejReason(""); });
  const reproduce = useAction(async () => setRepro(await api.workpapers.reproduce(w.id)));
  const fourEyes = me.firm.settings.four_eyes !== false;
  const isAuthor = w.prepared_by === me.user.id;
  const selfBlocked = fourEyes && isAuthor;
  const manifest = w.manifest ?? {};

  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{w.template_code} <Badge>template v{w.template_version}</Badge> <Badge tone="blue">workpaper v{w.version}</Badge></span>}
      actions={<span className="text-xs text-slate-600">Generated {fmtDateTime(w.created_at)}</span>}>
      <div className="space-y-4">
        <ApprovalBanner status={w.stale ? "stale" : w.status}
          detail={w.status === "approved" ? `by ${memberName(members.data, w.approved_by)} on ${fmtDateTime(w.approved_at)}` : w.status === "in_review" ? `submitted ${fmtDateTime(w.submitted_at)} by ${memberName(members.data, w.prepared_by)}` : w.reject_reason ? `Returned: ${w.reject_reason}` : `prepared by ${memberName(members.data, w.prepared_by)}`} />

        <div className="flex flex-wrap gap-2">
          <Button onClick={() => dl.run("xlsx")} busy={dl.busy}>Excel workpaper ({label})</Button>
          <Button variant="secondary" onClick={() => dl.run("binder")} busy={dl.busy}>PDF binder ({label})</Button>
          <Button variant="secondary" onClick={() => dl.run("csv")} busy={dl.busy}>Exceptions CSV</Button>
          <Button variant="ghost" onClick={() => reproduce.run()} busy={reproduce.busy} title="Regenerate from the frozen manifest and compare hashes (F-058)">Reproduce</Button>
        </div>
        <ErrorBox error={dl.error ?? reproduce.error} />
        {repro && (
          <div role="status" className={`rounded border p-2 text-sm ${repro.match ? "border-emerald-300 bg-emerald-50 text-emerald-900" : "border-red-300 bg-red-50 text-red-900"}`}>
            <strong>{repro.match ? "Reproduced exactly." : "Reproduction differs."}</strong>
            <span className="ml-2 font-mono text-xs">original {String(repro.original_hash ?? "—").slice(0, 16)} · reproduced {String(repro.reproduced_hash ?? "—").slice(0, 16)}</span>
          </div>
        )}

        {/* Maker-checker (F-039) */}
        <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
          {can("write") && (w.status === "draft" || w.status === "rejected") && <Button variant="secondary" onClick={() => submit.run()} busy={submit.busy}>Submit for review</Button>}
          {can("approve") && w.status === "in_review" && (
            <>
              <Button variant="success" onClick={() => approve.run()} busy={approve.busy} disabled={selfBlocked} title={selfBlocked ? "Four-eyes is on: the preparer cannot approve their own workpaper" : undefined}>Approve</Button>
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
          <summary className="cursor-pointer font-medium">Frozen versions (manifest)</summary>
          <div className="mt-2"><KeyValues data={manifest as Record<string, unknown>} /></div>
        </details>
        <CommentThread engagementId={e.id} refType="workpaper" refId={w.id} refVersion={String(w.version)} compact />
      </div>
    </Card>
  );
}
