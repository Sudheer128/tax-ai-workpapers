"use client";
import { useState } from "react";
import type { CodingApplyOut, CodingSuggestion } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Amount, Confidence, EvidenceLink } from "@/components/evidence";
import { AiDraft, Button, Card, Empty, ErrorBox, Input, Loading, StatusChip, Table, td, fmtDate } from "@/components/ui";

type Row = CodingSuggestion & { code: string; selected: boolean };

export default function Coding() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [bulk, setBulk] = useState("");
  const [result, setResult] = useState<CodingApplyOut | null>(null);
  const toRows = (list: CodingSuggestion[]) => list.map((s) => ({ ...s, code: s.final_code ?? s.suggested_code, selected: false }));
  const existing = useQuery<CodingSuggestion[]>(() => api.ai.listCodingSuggestions(e.id), [e.id]);
  const shown = rows ?? (existing.data ? toRows(existing.data) : null);
  const load = useAction(async () => setRows(toRows(await api.ai.codingSuggestions(e.id))));
  const apply = useAction(async (accept: boolean) => {
    const sel = (shown ?? []).filter((r) => r.selected && r.status === "pending");
    const out = await api.ai.applyCoding({ items: sel.map((r) => ({ txn_id: r.txn_id, account_code: r.code, accept })) });
    setResult(out);
    const byTxn = new Map(out.results.map((x) => [x.txn_id, x]));
    setRows((shown ?? []).map((r) => {
      const x = byTxn.get(r.txn_id);
      return x ? { ...r, status: x.status, final_code: x.account_code, code: x.account_code ?? r.code, selected: false } : r;
    }));
  });
  const set = (id: string, patch: Partial<Row>) => setRows((shown ?? []).map((r) => (r.id === id ? { ...r, ...patch } : r)));
  const selCount = (shown ?? []).filter((r) => r.selected).length;
  const pending = (shown ?? []).filter((r) => r.status === "pending");

  return (
    <Card title={<span className="flex items-center gap-2">Transaction coding suggestions (F-035) <AiDraft /></span>}
      actions={<Button onClick={() => load.run()} busy={load.busy}>Suggest codes for uncoded transactions</Button>}>
      <p className="mb-3 text-sm text-slate-700">Suggestions learn only from <strong>your firm’s</strong> past approved codings. Nothing is posted until a reviewer accepts it; you can correct codes in bulk before accepting.</p>
      <ErrorBox error={load.error ?? apply.error ?? existing.error} />
      {result && <p role="status" className="mb-2 rounded bg-emerald-50 px-2 py-1 text-sm text-emerald-900">{result.approved} accepted · {result.corrected} corrected · {result.rejected} rejected</p>}
      {existing.loading && !shown ? <Loading /> : !shown || shown.length === 0 ? <Empty title="No suggestions yet">Click “Suggest codes” to draft account codes for transactions that have none.</Empty> : (
        <>
          {can("write") && (
            <div className="mb-3 flex flex-wrap items-end gap-2 rounded border border-slate-200 bg-slate-50 p-2">
              <span className="text-sm">{selCount} selected</span>
              <Button size="sm" variant="ghost" onClick={() => setRows((shown ?? []).map((r) => ({ ...r, selected: r.status === "pending" })))}>Select all pending ({pending.length})</Button>
              <label className="text-sm">Bulk set code<Input className="mt-1 w-40 py-1" value={bulk} onChange={(ev) => setBulk(ev.target.value)} /></label>
              <Button size="sm" variant="secondary" disabled={!bulk || !selCount} onClick={() => setRows((shown ?? []).map((r) => (r.selected ? { ...r, code: bulk } : r)))}>Apply to selected</Button>
              <Button size="sm" variant="success" disabled={!selCount} busy={apply.busy} onClick={() => apply.run(true)}>Accept selected</Button>
              <Button size="sm" variant="danger" disabled={!selCount} busy={apply.busy} onClick={() => apply.run(false)}>Reject selected</Button>
            </div>
          )}
          <Table head={["", "Date", "Description", "Amount", "Suggested code", "Confidence", "Why", "Status"]} caption="Coding suggestions">
            {shown.map((r) => {
              const ev = { refType: "transaction" as const, refId: r.txn_id, label: r.description, engagementId: e.id };
              const editable = can("write") && r.status === "pending";
              return (
                <tr key={r.id} className={r.status !== "pending" ? "opacity-60" : ""}>
                  <td className={td}>{editable && <input type="checkbox" aria-label="Select suggestion" checked={r.selected} onChange={(ev2) => set(r.id, { selected: ev2.target.checked })} />}</td>
                  <td className={td}>{fmtDate(r.txn_date)}</td>
                  <td className={td}><EvidenceLink ev={ev}>{r.description || "View transaction"}</EvidenceLink> <span className="text-xs text-slate-600">{r.direction}</span></td>
                  <td className={`${td} text-right`}><Amount paise={r.amount_paise} ev={ev} /></td>
                  <td className={td}>{editable ? <><label className="sr-only" htmlFor={`code-${r.id}`}>Account code</label><Input id={`code-${r.id}`} value={r.code} onChange={(ev2) => set(r.id, { code: ev2.target.value })} className="w-36 py-1 text-xs" /></> : r.final_code ?? r.suggested_code}{r.code !== r.suggested_code && <span className="block text-[11px] text-blue-800">AI suggested {r.suggested_code}</span>}</td>
                  <td className={td}><Confidence value={r.confidence} /></td>
                  <td className={`${td} max-w-64 text-xs`}>{r.reason}</td>
                  <td className={td}><StatusChip status={r.status} /></td>
                </tr>
              );
            })}
          </Table>
        </>
      )}
    </Card>
  );
}
