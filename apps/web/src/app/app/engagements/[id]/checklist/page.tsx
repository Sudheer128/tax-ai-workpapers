"use client";
import { useState } from "react";
import Link from "next/link";
import type { ChecklistAdvice, ChecklistItem, OutreachOut, PortalRequest } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { AiDraft, Badge, Button, Card, Empty, ErrorBox, Input, Loading, StatusChip, TextField } from "@/components/ui";

export default function Checklist() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const items = useQuery<ChecklistItem[]>(() => api.platform.checklist(e.id), [e.id]);
  const requests = useQuery<PortalRequest[]>(() => api.platform.portalRequests({ engagement_id: e.id }), [e.id]);
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [title, setTitle] = useState("Documents needed for your return");
  const [advice, setAdvice] = useState<ChecklistAdvice | null>(null);
  const [draft, setDraft] = useState<OutreachOut | null>(null);
  const [recipient, setRecipient] = useState("");
  const update = (n: ChecklistItem) => items.setData((p) => (p ?? []).map((x) => (x.id === n.id ? { ...x, ...n } : x)));

  const createReq = useAction(async () => {
    const r = await api.platform.createPortalRequest({ engagement_id: e.id, title, checklist_item_ids: Object.keys(picked).filter((k) => picked[k]) });
    requests.setData((p) => [r, ...(p ?? [])]); setPicked({});
  });
  const getAdvice = useAction(async () => setAdvice(await api.ai.checklistAdvice(e.id)));
  const outreach = useAction(async () => setDraft(await api.ai.outreachDraft(e.id, { channel: "email", recipient: recipient.trim() || null })));

  const list = items.data ?? [];
  const counts = { missing: list.filter((i) => i.status === "missing").length, received: list.filter((i) => i.status === "received").length, waived: list.filter((i) => i.status === "waived").length };
  const engRequests = requests.data ?? [];

  return (
    <div className="grid gap-5 xl:grid-cols-[3fr_2fr]">
      <Card title="Document checklist (F-007)" actions={<span className="flex gap-2 text-xs"><Badge tone="red">{counts.missing} missing</Badge><Badge tone="green">{counts.received} received</Badge><Badge>{counts.waived} waived</Badge></span>}>
        <p className="mb-3 text-sm text-slate-700">Built from the template for <strong>{e.engagement_type.replace("_", " ")}</strong>, FY {e.financial_year} ({e.tax_law}). Items turn “received” when a matching document is processed.</p>
        {items.loading ? <Loading /> : items.error ? <ErrorBox error={items.error} /> : list.length === 0 ? <Empty title="No checklist items" /> : (
          <ul className="divide-y divide-slate-100">
            {list.map((i) => <ChecklistRow key={i.id} i={i} canEdit={can("write")} picked={!!picked[i.id]} onPick={(v) => setPicked({ ...picked, [i.id]: v })} onChange={update} />)}
          </ul>
        )}
        {can("write") && <AddItem onAdd={async (label) => { const n = await api.platform.addChecklistItem(e.id, { code: `custom_${label.toLowerCase().replace(/[^a-z0-9]+/g, "_").slice(0, 40)}`, label, required: true }); items.setData((p) => [...(p ?? []), n]); }} />}
      </Card>

      <div className="space-y-5">
        {can("write") && (
          <Card title="Request documents from the client (F-006)">
            <p className="mb-2 text-sm text-slate-700">Tick missing items on the left, then send a secure request. The client sees only this request and their own documents.</p>
            <TextField label="Request title" value={title} onChange={(ev) => setTitle(ev.target.value)} />
            <Button className="mt-2" onClick={() => createReq.run()} busy={createReq.busy} disabled={!Object.values(picked).some(Boolean) || !title}>Create portal request ({Object.values(picked).filter(Boolean).length})</Button>
            <ErrorBox error={createReq.error} />
            <h3 className="mt-4 text-sm font-semibold">Requests for this engagement</h3>
            {requests.loading ? <Loading /> : requests.error ? <ErrorBox error={requests.error} /> : engRequests.length === 0 ? <p className="text-sm text-slate-600">None yet.</p> :
              <ul className="mt-1 space-y-1 text-sm">{engRequests.map((r) => <li key={r.id} className="flex items-center justify-between rounded border border-slate-200 px-2 py-1"><span>{r.title} <span className="text-xs text-slate-600">({r.items.filter((i) => i.status === "received").length}/{r.items.length} received)</span></span><StatusChip status={r.status} /></li>)}</ul>}
          </Card>
        )}
        <Card title="Checklist advice" actions={<Button size="sm" variant="secondary" onClick={() => getAdvice.run()} busy={getAdvice.busy}>Get advice</Button>}>
          <ErrorBox error={getAdvice.error} />
          {advice ? (
            <div className="space-y-2 text-sm"><AiDraft />
              {advice.missing.length === 0 ? <p>Nothing is missing: {advice.received_count} items received.</p> :
                advice.missing.map((a) => <p key={a.id}><strong>{a.label}:</strong> {a.advice}</p>)}
              {advice.waived.length > 0 && <p className="text-xs text-slate-600">{advice.waived.length} waived items are not chased.</p>}
            </div>
          ) : <p className="text-sm text-slate-600">Ask AI which gaps matter most for this engagement type and year.</p>}
        </Card>
        {can("write") && (
          <Card title="Follow up with the client (F-043)">
            <p className="text-sm text-slate-700">Drafts a specific message from the open gaps. It goes to the outbox as a draft: <strong>nothing is sent without a person approving it</strong>.</p>
            <TextField label="Recipient email (optional if the client has a portal login)" type="email" value={recipient} onChange={(ev) => setRecipient(ev.target.value)} />
            <Button className="mt-2" variant="secondary" onClick={() => outreach.run()} busy={outreach.busy}>Draft follow-up message</Button>
            <ErrorBox error={outreach.error} />
            {draft && <div className="mt-3 rounded border border-violet-200 bg-violet-50 p-2 text-sm"><AiDraft /> <p className="mt-1 text-xs text-slate-600">To {draft.outbox_message.recipient} · covers {draft.items.map((i) => i.label).join(", ")}</p><p className="mt-1 font-medium">{draft.outbox_message.subject}</p><p className="whitespace-pre-wrap">{draft.outbox_message.body}</p><p className="mt-1 text-xs text-slate-600">{draft.note}</p><Link className="mt-1 inline-block font-medium text-brand underline" href="/app/outbox">Review and approve in Outbox</Link></div>}
          </Card>
        )}
      </div>
    </div>
  );
}

function ChecklistRow({ i, canEdit, picked, onPick, onChange }: { i: ChecklistItem; canEdit: boolean; picked: boolean; onPick: (v: boolean) => void; onChange: (i: ChecklistItem) => void }) {
  const [waiving, setWaiving] = useState(false);
  const [reason, setReason] = useState("");
  const upd = useAction(async (status: ChecklistItem["status"], waived_reason?: string) => { onChange(await api.platform.updateChecklistItem(i.id, { status, waived_reason })); setWaiving(false); });
  return (
    <li className="py-2">
      <div className="flex flex-wrap items-center gap-2">
        {canEdit && i.status === "missing" && <input type="checkbox" aria-label={`Include ${i.label} in client request`} checked={picked} onChange={(ev) => onPick(ev.target.checked)} />}
        <span className="flex-1 text-sm font-medium text-slate-900">{i.label} {!i.required && <span className="text-xs font-normal text-slate-600">(if applicable)</span>}</span>
        <StatusChip status={i.status} />
        {canEdit && i.status !== "waived" && <Button size="sm" variant="ghost" onClick={() => setWaiving(!waiving)}>Waive…</Button>}
        {canEdit && i.status === "missing" && <Button size="sm" variant="ghost" onClick={() => upd.run("received")}>Mark received</Button>}
        {canEdit && i.status !== "missing" && <Button size="sm" variant="ghost" onClick={() => upd.run("missing")}>Reset</Button>}
      </div>
      {i.status === "waived" && i.waived_reason && <p className="ml-6 text-xs text-slate-600">Waived: {i.waived_reason}</p>}
      {waiving && (
        <form className="ml-6 mt-1 flex gap-2" onSubmit={(ev) => { ev.preventDefault(); void upd.run("waived", reason); }}>
          <label className="sr-only" htmlFor={`wr-${i.id}`}>Waiver reason</label>
          <Input id={`wr-${i.id}`} placeholder="Reason (required)" value={reason} onChange={(ev) => setReason(ev.target.value)} className="py-1" />
          <Button size="sm" type="submit" disabled={!reason.trim()} busy={upd.busy}>Waive</Button>
        </form>
      )}
      <ErrorBox error={upd.error} />
    </li>
  );
}

function AddItem({ onAdd }: { onAdd: (label: string) => Promise<void> }) {
  const [label, setLabel] = useState("");
  const add = useAction(async () => { await onAdd(label); setLabel(""); });
  return (
    <form className="mt-3 flex gap-2 border-t border-slate-100 pt-3" onSubmit={(ev) => { ev.preventDefault(); void add.run(); }}>
      <label className="sr-only" htmlFor="newitem">New checklist item</label>
      <Input id="newitem" placeholder="Add a custom item, e.g. Foreign bank statement" value={label} onChange={(ev) => setLabel(ev.target.value)} />
      <Button type="submit" variant="secondary" disabled={!label.trim()} busy={add.busy}>Add</Button>
      <ErrorBox error={add.error} />
    </form>
  );
}
