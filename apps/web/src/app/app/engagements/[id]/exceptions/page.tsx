"use client";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { RECON_KINDS, formatINR, sumPaise, type AIExplanation, type Disposition, type ReconException, type Transaction } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Amount, EvidenceLink } from "@/components/evidence";
import { CommentThread, memberName, useMembers } from "@/components/comments";
import { Citations } from "@/components/citations";
import { AiDraft, Badge, Button, Card, Empty, ErrorBox, Input, Loading, Select, SelectField, StatusChip, TextField, cx, fmtDate, fmtDateTime, humanize } from "@/components/ui";

const SEV: Record<string, number> = { critical: 0, high: 1, medium: 2, low: 3 };

function Exceptions() {
  const { engagement: e } = useEngagement();
  const sp = useSearchParams();
  const [status, setStatus] = useState(sp.get("status") ?? "open");
  const [kind, setKind] = useState(sp.get("recon_kind") ?? "");
  const q = useQuery<ReconException[]>(() => api.recon.exceptions(e.id, { status: status || undefined, recon_kind: kind || undefined }), [e.id, status, kind]);
  const members = useMembers();
  const [sel, setSel] = useState<string | null>(sp.get("focus"));
  const list = [...(q.data ?? [])]
    .sort((a, b) => (SEV[a.severity] ?? 9) - (SEV[b.severity] ?? 9) || Math.abs(b.amount_paise) - Math.abs(a.amount_paise));
  const current = list.find((x) => x.id === sel) ?? list[0];
  const update = (x: ReconException) => q.setData((p) => (p ?? []).map((y) => (y.id === x.id ? { ...y, ...x } : y)));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">Status<Select value={status} onChange={(ev) => setStatus(ev.target.value)} className="mt-1 w-36"><option value="">All</option><option value="open">Open</option><option value="resolved">Resolved</option><option value="waived">Waived</option><option value="obsolete">Obsolete (no longer occurs)</option></Select></label>
        <label className="text-sm">Reconciliation<Select value={kind} onChange={(ev) => setKind(ev.target.value)} className="mt-1 w-56"><option value="">All</option>{RECON_KINDS.map((k) => <option key={k.kind} value={k.kind}>{k.label}</option>)}</Select></label>
        <p className="text-sm text-slate-700">{list.length} exception{list.length === 1 ? "" : "s"} · total <span className="num font-medium">{formatINR(sumPaise(list.map((x) => Math.abs(x.amount_paise))))}</span></p>
      </div>
      {q.loading && !q.data ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : list.length === 0 ? <Empty title="No exceptions">Run a reconciliation to find mismatches, or change the filters.</Empty> : (
        <div className="grid gap-4 lg:grid-cols-[minmax(320px,1fr)_2fr]">
          <Card title="Exception ledger">
            <ul className="-m-2 max-h-[72vh] space-y-1 overflow-y-auto p-2">
              {list.map((x) => (
                <li key={x.id}>
                  <button onClick={() => setSel(x.id)} aria-current={current?.id === x.id} data-testid="exception-item"
                    className={cx("w-full rounded-md border px-3 py-2 text-left text-sm", current?.id === x.id ? "border-brand bg-blue-50" : "border-slate-200 bg-white hover:bg-slate-50")}>
                    <span className="flex items-center gap-2"><StatusChip status={x.severity} /><span className="flex-1 font-medium">{humanize(x.kind)}</span><span className="num">{formatINR(x.amount_paise)}</span></span>
                    <span className="mt-0.5 flex items-center gap-2 text-xs text-slate-600"><StatusChip status={x.status} />{x.assignee_id ? memberName(members.data, x.assignee_id) : "Unassigned"}{x.due_date && ` · due ${fmtDate(x.due_date)}`}{x.overdue && <Badge tone="red">overdue</Badge>}</span>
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
    <div className="rounded border border-slate-200 p-3 text-sm" data-testid="exception-txn">
      <p className="text-xs font-semibold uppercase text-slate-600">{title} · {t.source_kind}</p>
      <p className="mt-1 text-lg"><Amount paise={t.amount_paise} ev={ev} /> <span className="text-xs text-slate-600">{t.direction}</span></p>
      <p><EvidenceLink ev={ev}>{t.description || "—"}</EvidenceLink></p>
      <p className="text-xs text-slate-600">{fmtDate(t.txn_date)}{t.reference && ` · ref ${t.reference}`}{t.counterparty && ` · ${t.counterparty}`}</p>
      <p className="text-xs text-slate-600">{t.document_name}{t.page_no ? ` · p.${t.page_no}` : ` · row ${t.row_index + 1}`}</p>
    </div>
  );
}

function ExceptionDetail({ x, onChange }: { x: ReconException; onChange: (x: ReconException) => void }) {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const members = useMembers();
  const dispositions = useQuery<Disposition[]>(() => api.recon.dispositions(), []);
  const [disp, setDisp] = useState("");
  const [reason, setReason] = useState("");
  const [matchId, setMatchId] = useState("");
  const [waiveReason, setWaiveReason] = useState("");
  const [explain, setExplain] = useState<AIExplanation | null>(x.ai_explanation);
  const [taskMade, setTaskMade] = useState(false);
  const chosen = disp || dispositions.data?.[0]?.code || "";

  const resolve = useAction(async () => { onChange(await api.recon.resolve(x.id, { disposition: chosen, reason, match_txn_id: chosen === "manual_match" ? matchId || null : null })); setReason(""); });
  const waive = useAction(async () => { onChange(await api.recon.waive(x.id, waiveReason)); setWaiveReason(""); });
  const reopen = useAction(async () => onChange(await api.recon.reopen(x.id)));
  const assign = useAction(async (patch: { assignee_id?: string | null; due_date?: string | null }) => onChange(await api.recon.updateException(x.id, patch)));
  const ai = useAction(async () => setExplain(await api.recon.explain(x.id)));
  const approveAi = useAction(async () => setExplain(await api.recon.approveExplanation(x.id)));
  const task = useAction(async () => { await api.platform.createTask(e.id, { title: `Resolve ${humanize(x.kind)} ${formatINR(x.amount_paise)}`, ref_type: "exception", ref_id: x.id, assignee_id: x.assignee_id, due_date: x.due_date }); setTaskMade(true); });
  const open = x.status === "open";
  const firstTxn = x.left_txn ?? x.right_txn;

  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{humanize(x.kind)} <StatusChip status={x.severity} /> <StatusChip status={x.status} /></span>}
      actions={<span className="font-mono text-xs text-slate-600" title="Stable across re-runs">{x.stable_key.slice(0, 16)}</span>}>
      <div className="space-y-4" data-testid="exception-detail">
        <div>
          <p className="text-xs uppercase tracking-wide text-slate-600">{humanize(x.recon_kind)} · amount</p>
          <p className="text-2xl"><Amount paise={x.amount_paise} ev={firstTxn ? { refType: "transaction", refId: firstTxn.id, label: "Exception amount", engagementId: e.id } : null} /></p>
          {x.explanation && <p className="mt-1 text-sm text-slate-800">{x.explanation}</p>}
        </div>
        <div className="grid gap-3 md:grid-cols-2">
          <TxnCard t={x.left_txn} title="Left side" engagementId={e.id} />
          <TxnCard t={x.right_txn} title="Right side" engagementId={e.id} />
        </div>
        {x.candidates.length > 0 && (
          <div>
            <p className="mb-1 text-sm font-semibold">Possible counterparts <span className="font-normal text-slate-600">(ranked by similarity; pick one to match manually)</span></p>
            <ul className="space-y-1">{x.candidates.map((c) => (
              <li key={c.txn_id} className="flex items-center gap-2 rounded border border-slate-200 px-2 py-1 text-sm">
                {open && can("write") && <input type="radio" name={`cand-${x.id}`} aria-label={`Use candidate ${c.description}`} checked={matchId === c.txn_id} onChange={() => { setMatchId(c.txn_id); setDisp("manual_match"); }} />}
                <span className="flex-1">{fmtDate(c.date)} · {c.description}{c.reference && ` · ${c.reference}`} <span className="text-xs text-slate-600">({c.similarity}% similar{c.date_diff_days ? `, ${c.date_diff_days} d apart` : ""}{c.diff_paise ? `, differs by ${formatINR(c.diff_paise)}` : ""})</span></span>
                <Amount paise={c.amount_paise} ev={{ refType: "transaction", refId: c.txn_id, engagementId: e.id }} />
              </li>
            ))}</ul>
          </div>
        )}

        {/* AI explanation (F-032): never changes the deterministic numbers above. */}
        <div className="rounded-md border border-violet-200 bg-violet-50/40 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="flex items-center gap-2 text-sm font-semibold">AI explanation <AiDraft />{explain?.status === "approved" && <Badge tone="green">approved by {memberName(members.data, explain.approved_by)}</Badge>}</p>
            <div className="flex gap-2">
              {explain && explain.status !== "approved" && can("review") && <Button size="sm" variant="secondary" onClick={() => approveAi.run()} busy={approveAi.busy}>Approve explanation</Button>}
              <Button size="sm" variant="secondary" onClick={() => ai.run()} busy={ai.busy}>{explain ? "Regenerate" : "Explain with AI"}</Button>
            </div>
          </div>
          <ErrorBox error={ai.error ?? approveAi.error} />
          {explain ? (
            <div className="mt-2 space-y-2 text-sm">
              {explain.fallback && <p className="rounded bg-amber-50 px-2 py-1 text-xs text-amber-900">The {explain.fallback.rejected_route} answer was discarded because it failed the evidence check{explain.fallback.numbers.length ? ` (numbers not in the evidence: ${explain.fallback.numbers.join(", ")})` : ""}. Showing the rule-based explanation instead.</p>}
              <p className="whitespace-pre-wrap">{explain.text}</p>
              {explain.hypotheses.length > 0 && <div><p className="text-xs font-semibold uppercase text-slate-600">Possible causes (unverified)</p><ul className="list-disc pl-5">{explain.hypotheses.map((h, i) => <li key={i}>{h.text} <span className="text-xs text-slate-600">({h.likelihood}{h.citations.length ? `; ${h.citations.join(", ")}` : ""})</span></li>)}</ul></div>}
              {explain.next_evidence.length > 0 && <div><p className="text-xs font-semibold uppercase text-slate-600">Evidence that would settle it</p><ul className="list-disc pl-5">{explain.next_evidence.map((h, i) => <li key={i}>{h}</li>)}</ul></div>}
              <Citations items={explain.citations} engagementId={e.id} />
              <p className="text-xs text-slate-600">{explain.label} · numbers checked against evidence: {explain.numeric_check} · {explain.model} via {explain.route} · {fmtDateTime(explain.generated_at)}</p>
            </div>
          ) : <p className="mt-1 text-xs text-slate-600">Get a draft explanation of likely causes, citing the rows involved. It does not change any amount or resolve the exception.</p>}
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
            <form className="space-y-2" onSubmit={(ev) => { ev.preventDefault(); void resolve.run(); }} aria-label="Resolve exception">
              <p className="text-sm font-semibold">Resolve</p>
              <SelectField label="Disposition" value={chosen} onChange={(ev) => setDisp(ev.target.value)}>
                {(dispositions.data ?? []).map((d) => <option key={d.code} value={d.code}>{d.label}</option>)}
              </SelectField>
              {chosen === "manual_match" && !matchId && <p className="text-xs text-amber-800">Pick a counterpart above to match manually.</p>}
              <TextField label="Reason (required, kept in the audit trail)" value={reason} onChange={(ev) => setReason(ev.target.value)} required />
              <ErrorBox error={resolve.error ?? dispositions.error} />
              <Button type="submit" variant="success" busy={resolve.busy} disabled={!reason.trim() || !chosen || (chosen === "manual_match" && !matchId)}>Resolve</Button>
            </form>
            <form className="space-y-2" onSubmit={(ev) => { ev.preventDefault(); void waive.run(); }} aria-label="Waive exception">
              <p className="text-sm font-semibold">Waive</p>
              <label className="text-sm" htmlFor={`w-${x.id}`}>Reason for waiving (required)</label>
              <Input id={`w-${x.id}`} value={waiveReason} onChange={(ev) => setWaiveReason(ev.target.value)} />
              <ErrorBox error={waive.error} />
              <Button type="submit" variant="secondary" busy={waive.busy} disabled={!waiveReason.trim()}>Waive</Button>
            </form>
          </div>
        ) : !open && (
          <div className="rounded border border-slate-200 bg-slate-50 p-3 text-sm" data-testid="exception-outcome">
            <p><strong>{x.status === "waived" ? "Waived" : x.status === "obsolete" ? "Obsolete — no longer occurs on the latest run" : "Resolved"}</strong>{x.disposition && ` as ${dispositions.data?.find((d) => d.code === x.disposition)?.label ?? humanize(x.disposition)}`}{x.resolved_by && <> by {memberName(members.data, x.resolved_by)} on {fmtDateTime(x.resolved_at)}</>}</p>
            {x.reason && <p className="mt-1">Reason: {x.reason}</p>}
            {can("write") && x.status !== "obsolete" && <Button className="mt-2" size="sm" variant="secondary" onClick={() => reopen.run()} busy={reopen.busy}>Reopen</Button>}
            <ErrorBox error={reopen.error} />
          </div>
        )}
        <div className="border-t border-slate-200 pt-3"><CommentThread engagementId={e.id} refType="exception" refId={x.id} /></div>
      </div>
    </Card>
  );
}

export default function Page() { return <Suspense><Exceptions /></Suspense>; }
