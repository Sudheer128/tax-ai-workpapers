"use client";
import type { OutboxMessage } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { memberName, useMembers } from "@/components/comments";
import { AiDraft, Badge, Button, Card, Empty, ErrorBox, Loading, PageHeader, StatusChip, fmtDateTime } from "@/components/ui";

/** Outbox (F-043): every client message waits for human approval; nothing is auto-sent. */
export default function Outbox() {
  const q = useQuery<OutboxMessage[]>(() => api.platform.outbox(), []);
  const order = { draft: 0, approved: 1, failed: 2, sent: 3 } as Record<string, number>;
  const list = [...(q.data ?? [])].sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9) || b.created_at.localeCompare(a.created_at));
  return (
    <div className="space-y-5">
      <PageHeader title="Outbox" subtitle="Messages to clients. A person approves every message before it can be sent." />
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : list.length === 0 ? <Empty title="Outbox is empty">Draft follow-ups from an engagement’s Checklist tab.</Empty> :
        <div className="space-y-3">{list.map((m) => <MessageCard key={m.id} m={m} onChange={(n) => q.setData((p) => (p ?? []).map((x) => (x.id === n.id ? { ...x, ...n } : x)))} />)}</div>}
    </div>
  );
}

function MessageCard({ m, onChange }: { m: OutboxMessage; onChange: (m: OutboxMessage) => void }) {
  const { can } = useSession();
  const members = useMembers();
  const approve = useAction(async () => onChange(await api.platform.approveOutbox(m.id)));
  const send = useAction(async () => onChange(await api.platform.sendOutbox(m.id)));
  const discard = useAction(async () => { await api.platform.discardOutbox(m.id); onChange({ ...m, status: "discarded" }); });
  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{m.subject ?? "(no subject)"} <StatusChip status={m.status} /> {m.drafted_by_ai && <AiDraft />}</span>}
      actions={<span className="text-xs text-slate-600"><Badge>{m.channel}</Badge> to {m.recipient} · {fmtDateTime(m.created_at)}</span>}>
      <p className="whitespace-pre-wrap text-sm text-slate-900">{m.body}</p>
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3 text-sm">
        {m.status === "draft" && can("write") && <><Button variant="success" onClick={() => approve.run()} busy={approve.busy}>I’ve read it — approve</Button><Button variant="ghost" onClick={() => discard.run()} busy={discard.busy}>Discard</Button></>}
        {m.status === "approved" && can("write") && <Button onClick={() => send.run()} busy={send.busy}>Send now</Button>}
        {m.approved_by && <span className="text-slate-700">Approved by {memberName(members.data, m.approved_by)}</span>}
        {m.sent_at && <span className="text-slate-700">Sent {fmtDateTime(m.sent_at)}</span>}
        {m.last_error && <span className="text-red-800">Delivery error: {m.last_error}</span>}
      </div>
      <ErrorBox error={approve.error ?? send.error ?? discard.error} />
    </Card>
  );
}
