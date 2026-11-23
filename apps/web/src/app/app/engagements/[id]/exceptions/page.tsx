"use client";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { RECON_KINDS, formatINR, type AIExplanation, type ReconException, type Transaction } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Amount, EvidenceLink } from "@/components/evidence";
import { CommentThread, memberName, useMembers } from "@/components/comments";
import { Citations } from "@/components/citations";
import { AiDraft, Badge, Button, Card, Empty, ErrorBox, Input, Loading, Select, SelectField, StatusChip, TextField, cx, fmtDate, fmtDateTime, humanize } from "@/components/ui";

const SEV: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };
const DISPOSITIONS: [string, string][] = [
  ["matched_manually", "Matched manually to a candidate"], ["timing_difference", "Timing difference (clears next period)"],
  ["booked_adjustment", "Adjustment booked in ledger"], ["client_confirmed", "Confirmed with client (evidence attached)"],
  ["not_applicable", "Not applicable to this engagement"], ["other", "Other (explain)"],
];

function Exceptions() {
  const { engagement: e } = useEngagement();
  const sp = useSearchParams();
  const [status, setStatus] = useState(sp.get("status") ?? "open");
  const [kind, setKind] = useState(sp.get("kind") ?? "");
  const q = useQuery<ReconException[]>(() => api.recon.exceptions(e.id, { status: status || undefined }), [e.id, status]);
  const members = useMembers();
  const [sel, setSel] = useState<string | null>(sp.get("focus"));
  const list = [...(q.data ?? [])].filter((x) => !kind || x.recon_kind === kind || x.kind === kind || !x.recon_kind)
    .sort((a, b) => (SEV[a.severity] ?? 9) - (SEV[b.severity] ?? 9) || Math.abs(b.amount_paise) - Math.abs(a.amount_paise));
  const current = list.find((x) => x.id === sel) ?? list[0];
  const update = (x: ReconException) => q.setData((p) => (p ?? []).map((y) => (y.id === x.id ? { ...y, ...x } : y)));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">Status<Select value={status} onChange={(ev) => setStatus(ev.target.value)} className="mt-1 w-36"><option value="">All</option><option value="open">Open</option><option value="resolved">Resolved</option><option value="waived">Waived</option></Select></label>
        <label className="text-sm">Reconciliation<Select value={kind} onChange={(ev) => setKind(ev.target.value)} className="mt-1 w-56"><option value="">All</option>{RECON_KINDS.map((k) => <option key={k.kind} value={k.kind}>{k.label}</option>)}</Select></label>
        <p className="text-sm text-slate-700">{list.length} exception{list.length === 1 ? "" : "s"} · total <span className="num font-medium">{formatINR(list.reduce((s, x) => s + BigInt(Math.abs(x.amount_paise)), 0n).toString())}</span></p>
      </div>
      {q.loading && !q.data ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : list.length === 0 ? <Empty title="No exceptions">Run a reconciliation to find mismatches, or change the filters.</Empty> : (
        <div className="grid gap-4 lg:grid-cols-[minmax(320px,1fr)_2fr]">
          <Card title="Exception ledger">
            <ul className="-m-2 max-h-[72vh] space-y-1 overflow-y-auto p-2">
              {list.map((x) => (
                <li key={x.id}>
                  <button onClick={() => setSel(x.id)} aria-current={current?.id === x.id}
                    className={cx("w-full rounded-md border px-3 py-2 text-left text-sm", current?.id === x.id ? "border-brand bg-blue-50" : "border-slate-200 bg-white hover:bg-slate-50")}>
                    <span className="flex items-center gap-2"><StatusChip status={x.severity} /><span className="flex-1 font-medium">{humanize(x.kind)}</span><span className="num">{formatINR(x.amount_paise)}</span></span>
                    <span className="mt-0.5 flex items-center gap-2 text-xs text-slate-600"><StatusChip status={x.status} />{x.assignee_id ? memberName(members.data, x.assignee_id) : "Unassigned"}{x.due_date && ` · due ${fmtDate(x.due_date)}`}</span>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          {current && <ExceptionDetail key={current.id} x={current} onChange={update} />}
        </div>
      )}
    </div>
  );
}

function TxnCard({ t, title, engagementId }: { t: Transaction | null; title: string; engagementId: string }) {
  if (!t) return <div className="rounded border border-dashed border-red-300 bg-red-50 p-3 text-sm text-red-900"><p className="text-xs font-semibold uppercase">{title}</p>No matching entry found.</div>;
  const ev = { refType: "transaction" as const, refId: t.id, label: t.description, engagementId };
  return (
    <div className="rounded border border-slate-200 p-3 text-sm">
      <p className="text-xs font-semibold uppercase text-slate-600">{title} · {t.source_kind}</p>
      <p className="mt-1 text-lg"><Amount paise={t.amount_paise} ev={ev} /> <span className="text-xs text-slate-600">{t.direction}</span></p>
      <p><EvidenceLink ev={ev}>{t.description || "—"}</EvidenceLink></p>
      <p className="text-xs text-slate-600">{fmtDate(t.txn_date)}{t.reference && ` · ref ${t.reference}`}{t.counterparty && ` · ${t.counterparty}`}{t.page_no && ` · p.${t.page_no}`}</p>
    </div>
  );
}

function ExceptionDetail({ x, onChange }: { x: ReconException; onChange: (x: ReconException) => void }) {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const members = useMembers();
  const [disp, setDisp] = useState(DISPOSITIONS[0][0]);
  const [reason, setReason] = useState("");
  const [matchId, setMatchId] = useState("");
  const [waiveReason, setWaiveReason] = useState("");
  const [explain, setExplain] = useState<AIExplanation | null>(x.ai_explanation);
  const [taskMade, setTaskMade] = useState(false);

  const resolve = useAction(async () => { onChange(await api.recon.resolve(x.id, { disposition: disp, reason, match_txn_id: matchId || null })); setReason(""); });
  const waive = useAction(async () => { onChange(await api.recon.waive(x.id, waiveReason)); setWaiveReason(""); });
  const reopen = useAction(async () => onChange(await api.recon.reopen(x.id)));
  const assign = useAction(async (patch: { assignee_id?: string | null; due_date?: string | null }) => onChange(await api.recon.updateException(x.id, patch)));
  const ai = useAction(async () => { const r = await api.recon.explain(x.id); setExplain("ai_explanation" in r ? r.ai_explanation : r); });
  const task = useAction(async () => { await api.platform.createTask(e.id, { title: `Resolve ${humanize(x.kind)} ${formatINR(x.amount_paise)}`, ref_type: "exception", ref_id: x.id, assignee_id: x.assignee_id, due_date: x.due_date }); setTaskMade(true); });
  const open = x.status === "open";
  const candidates = (x.candidates ?? []) as Transaction[];

  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{humanize(x.kind)} <StatusChip status={x.severity} /> <StatusChip status={x.status} /></span>}
      actions={<span className="font-mono text-xs text-slate-600" title="Stable across re-runs">{x.stable_key.slice(0, 16)}</span>}>
      <div className="space-y-4">
        <div>
          <p className="text-xs uppercase tracking-wide text-slate-600">Difference</p>
          <p className="text-2xl"><Amount paise={x.amount_paise} ev={x.left_txn ? { refType: "transaction", refId: x.left_txn.id, label: "Exception amount", engagementId: e.id } : x.right_txn ? { refType: "transaction", refId: x.right_txn.id, label: "Exception amount", engagementId: e.id } : null} /></p>
        </div>
        <div className="grid gap-3 md:grid-cols-2">
          <TxnCard t={x.left_txn} title="Source side" engagementId={e.id} />
          <TxnCard t={x.right_txn} title="Books side" engagementId={e.id} />
        </div>
        {candidates.length > 0 && (
          <div>
            <p className="mb-1 text-sm font-semibold">Candidate matches</p>
            <ul className="space-y-1">{candidates.map((c) => (
              <li key={c.id} className="flex items-center gap-2 rounded border border-slate-200 px-2 py-1 text-sm">
                {open && can("write") && <input type="radio" name={`cand-${x.id}`} aria-label={`Use candidate ${c.description ?? c.id}`} checked={matchId === c.id} onChange={() => { setMatchId(c.id); setDisp("matched_manually"); }} />}
                <span className="flex-1">{fmtDate(c.txn_date ?? null)} · {c.description ?? "—"}</span>
                {typeof c.amount_paise === "number" && <Amount paise={c.amount_paise} ev={{ refType: "transaction", refId: c.id, engagementId: e.id }} />}
              </li>
            ))}</ul>
          </div>
        )}

        {/* AI explanation (F-032): never changes the deterministic numbers above. */}
        <div className="rounded-md border border-violet-200 bg-violet-50/40 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="flex items-center gap-2 text-sm font-semibold">Explanation {explain && <AiDraft />}</p>
            <Button size="sm" variant="secondary" onClick={() => ai.run()} busy={ai.busy}>{explain ? "Regenerate" : "Explain with AI"}</Button>
          </div>
          <ErrorBox error={ai.error} />
          {explain ? (
            <div className="mt-2 space-y-2 text-sm">
              <p className="whitespace-pre-wrap">{explain.text}</p>
              {explain.hypotheses?.length > 0 && <div><p className="text-xs font-semibold uppercase text-slate-600">Possible causes (unverified)</p><ul className="list-disc pl-5">{explain.hypotheses.map((h, i) => <li key={i}>{h}</li>)}</ul></div>}
              {explain.next_evidence?.length > 0 && <div><p className="text-xs font-semibold uppercase text-slate-600">Evidence that would settle it</p><ul className="list-disc pl-5">{explain.next_evidence.map((h, i) => <li key={i}>{h}</li>)}</ul></div>}
              <Citations items={explain.citations ?? []} engagementId={e.id} />
              <p className="text-xs text-slate-600">AI draft: explains the mismatch from matched evidence. It does not change any amount or resolve the exception.</p>
            </div>
          ) : <p className="mt-1 text-xs text-slate-600">Get a draft explanation of likely causes, citing the rows involved.</p>}
        </div>

        {can("write") && (
          <div className="grid gap-3 md:grid-cols-2">
            <SelectField label="Assignee" value={x.assignee_id ?? ""} onChange={(ev) => assign.run({ assignee_id: ev.target.value || null })}>
              <option value="">Unassigned</option>{(members.data ?? []).filter((m) => m.role !== "client").map((m) => <option key={m.user_id} value={m.user_id}>{m.name}</option>)}
            </SelectField>
            <TextField label="Due date" type="date" value={x.due_date ?? ""} onChange={(ev) => assign.run({ due_date: ev.target.value || null })} />
            <div className="md:col-span-2 flex flex-wrap items-center gap-2"><ErrorBox error={assign.error} />
              <Button size="sm" variant="secondary" onClick={() => task.run()} busy={task.busy} disabled={taskMade}>{taskMade ? "Task created" : "Create task from this"}</Button><ErrorBox error={task.error} />
            </div>
          </div>
        )}

        {open && can("write") ? (
          <div className="grid gap-4 border-t border-slate-200 pt-4 md:grid-cols-2">
            <form className="space-y-2" onSubmit={(ev) => { ev.preventDefault(); void resolve.run(); }}>
              <p className="text-sm font-semibold">Resolve</p>
              <SelectField label="Disposition" value={disp} onChange={(ev) => setDisp(ev.target.value)}>{DISPOSITIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</SelectField>
              <TextField label="Reason (required, kept in the audit trail)" value={reason} onChange={(ev) => setReason(ev.target.value)} required />
              <ErrorBox error={resolve.error} />
              <Button type="submit" variant="success" busy={resolve.busy} disabled={!reason.trim()}>Resolve</Button>
            </form>
            <form className="space-y-2" onSubmit={(ev) => { ev.preventDefault(); void waive.run(); }}>
              <p className="text-sm font-semibold">Waive</p>
              <label className="text-sm" htmlFor={`w-${x.id}`}>Reason for waiving (required)</label>
              <Input id={`w-${x.id}`} value={waiveReason} onChange={(ev) => setWaiveReason(ev.target.value)} />
              <ErrorBox error={waive.error} />
              <Button type="submit" variant="secondary" busy={waive.busy} disabled={!waiveReason.trim()}>Waive</Button>
            </form>
          </div>
        ) : !open && (
          <div className="rounded border border-slate-200 bg-slate-50 p-3 text-sm">
            <p><strong>{x.status === "waived" ? "Waived" : "Resolved"}</strong>{x.disposition && ` as ${humanize(x.disposition)}`} by {memberName(members.data, x.resolved_by)} on {fmtDateTime(x.resolved_at)}</p>
            {x.reason && <p className="mt-1">Reason: {x.reason}</p>}
            {can("write") && <Button className="mt-2" size="sm" variant="secondary" onClick={() => reopen.run()} busy={reopen.busy}>Reopen</Button>}
            <ErrorBox error={reopen.error} />
          </div>
        )}
        <div className="border-t border-slate-200 pt-3"><CommentThread engagementId={e.id} refType="exception" refId={x.id} /></div>
      </div>
    </Card>
  );
}

export default function Page() { return <Suspense><Exceptions /></Suspense>; }
