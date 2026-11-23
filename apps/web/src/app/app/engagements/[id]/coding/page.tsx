"use client";
import { useState } from "react";
import type { CodingSuggestion } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Amount, Confidence, EvidenceLink } from "@/components/evidence";
import { AiDraft, Button, Card, Empty, ErrorBox, Input, Table, td, fmtDate } from "@/components/ui";

type Row = CodingSuggestion & { code: string; selected: boolean; decided?: "accepted" | "rejected" };

export default function Coding() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [bulk, setBulk] = useState("");
  const load = useAction(async () => {
    const r = await api.ai.codingSuggestions(e.id);
    const list = Array.isArray(r) ? r : r.suggestions ?? [];
    setRows(list.map((s) => ({ ...s, code: s.account_code, selected: false })));
  });
  const apply = useAction(async (accept: boolean) => {
    const sel = (rows ?? []).filter((r) => r.selected && !r.decided);
    await api.ai.applyCoding({ items: sel.map((r) => ({ txn_id: r.txn_id, account_code: r.code, accept })) });
    setRows((p) => (p ?? []).map((r) => (r.selected && !r.decided ? { ...r, decided: accept ? "accepted" : "rejected", selected: false } : r)));
  });
  const set = (id: string, patch: Partial<Row>) => setRows((p) => (p ?? []).map((r) => (r.txn_id === id ? { ...r, ...patch } : r)));
  const selCount = (rows ?? []).filter((r) => r.selected).length;
  const allPending = (rows ?? []).filter((r) => !r.decided);

  return (
    <Card title={<span className="flex items-center gap-2">Transaction coding suggestions (F-035) <AiDraft /></span>}
      actions={<Button onClick={() => load.run()} busy={load.busy}>{rows ? "Refresh suggestions" : "Get suggestions"}</Button>}>
      <p className="mb-3 text-sm text-slate-700">Suggestions learn only from <strong>your firm’s</strong> past approved codings. Nothing is posted until a reviewer accepts it; you can correct codes in bulk before accepting.</p>
      <ErrorBox error={load.error ?? apply.error} />
      {rows === null ? <Empty title="No suggestions loaded">Click “Get suggestions”.</Empty> : rows.length === 0 ? <Empty title="Nothing to code">Every transaction already has an account code.</Empty> : (
        <>
          {can("write") && (
            <div className="mb-3 flex flex-wrap items-end gap-2 rounded border border-slate-200 bg-slate-50 p-2">
              <span className="text-sm">{selCount} selected</span>
              <Button size="sm" variant="ghost" onClick={() => setRows((p) => (p ?? []).map((r) => ({ ...r, selected: !r.decided })))}>Select all pending ({allPending.length})</Button>
              <label className="text-sm">Bulk set code<Input className="mt-1 w-40 py-1" value={bulk} onChange={(ev) => setBulk(ev.target.value)} /></label>
              <Button size="sm" variant="secondary" disabled={!bulk || !selCount} onClick={() => setRows((p) => (p ?? []).map((r) => (r.selected ? { ...r, code: bulk } : r)))}>Apply to selected</Button>
              <Button size="sm" variant="success" disabled={!selCount} busy={apply.busy} onClick={() => apply.run(true)}>Accept selected</Button>
              <Button size="sm" variant="danger" disabled={!selCount} busy={apply.busy} onClick={() => apply.run(false)}>Reject selected</Button>
            </div>
          )}
          <Table head={["", "Date", "Description", "Amount", "Current", "Suggested code", "Confidence", "Why", "Decision"]} caption="Coding suggestions">
            {rows.map((r) => {
              const t = r.transaction;
              const ev = { refType: "transaction" as const, refId: r.txn_id, label: t?.description, engagementId: e.id };
              return (
                <tr key={r.txn_id} className={r.decided ? "opacity-60" : ""}>
                  <td className={td}>{can("write") && !r.decided && <input type="checkbox" aria-label="Select suggestion" checked={r.selected} onChange={(ev2) => set(r.txn_id, { selected: ev2.target.checked })} />}</td>
                  <td className={td}>{fmtDate(t?.txn_date ?? null)}</td>
                  <td className={td}><EvidenceLink ev={ev}>{t?.description ?? "View transaction"}</EvidenceLink></td>
                  <td className={`${td} text-right`}>{t ? <Amount paise={t.amount_paise} ev={ev} /> : "—"}</td>
                  <td className={td}>{r.current_account_code ?? t?.account_code ?? "—"}</td>
                  <td className={td}>{can("write") && !r.decided ? <><label className="sr-only" htmlFor={`code-${r.txn_id}`}>Account code</label><Input id={`code-${r.txn_id}`} value={r.code} onChange={(ev2) => set(r.txn_id, { code: ev2.target.value })} className="w-36 py-1 text-xs" /></> : r.code}{r.code !== r.account_code && <span className="block text-[11px] text-blue-800">corrected from {r.account_code}</span>}</td>
                  <td className={td}><Confidence value={r.confidence} /></td>
                  <td className={`${td} max-w-64 text-xs`}>{r.reason}</td>
                  <td className={td}>{r.decided ?? "pending"}</td>
                </tr>
              );
            })}
          </Table>
        </>
      )}
    </Card>
  );
}
