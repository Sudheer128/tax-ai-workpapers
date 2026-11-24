"use client";
import { useState } from "react";
import { SOURCE_KINDS, formatINR, sumPaise, type SourceKind, type Transaction } from "@taxai/shared-ts";
import { api, saveDownload } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Amount, EvidenceLink } from "@/components/evidence";
import { Badge, Button, Card, Empty, ErrorBox, Input, Loading, Select, Table, td, fmtDate } from "@/components/ui";

export default function Transactions() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const [kind, setKind] = useState<SourceKind | "">("");
  const [search, setSearch] = useState("");
  const q = useQuery<Transaction[]>(() => api.recon.transactions(e.id, { source_kind: kind || undefined }), [e.id, kind]);
  const exp = useAction(async (fmt: "csv" | "xlsx") => saveDownload(await api.integ.exportTransactions(e.id, fmt), `transactions.${fmt}`));
  const rows = (q.data ?? []).filter((t) => !search || `${t.description} ${t.counterparty ?? ""} ${t.reference ?? ""}`.toLowerCase().includes(search.toLowerCase()));
  const cr = sumPaise(rows.filter((t) => t.direction === "cr").map((t) => t.amount_paise));
  const dr = sumPaise(rows.filter((t) => t.direction === "dr").map((t) => t.amount_paise));

  return (
    <Card title={`Transactions (${rows.length})`} actions={<>
      <label className="text-sm"><span className="sr-only">Source</span><Select value={kind} onChange={(ev) => setKind(ev.target.value as SourceKind | "")} className="w-36"><option value="">All sources</option>{SOURCE_KINDS.map((k) => <option key={k} value={k}>{k}</option>)}</Select></label>
      <label className="text-sm"><span className="sr-only">Search</span><Input placeholder="Search description, party, ref" value={search} onChange={(ev) => setSearch(ev.target.value)} className="w-56" /></label>
      <Button variant="secondary" size="sm" onClick={() => exp.run("csv")} busy={exp.busy}>Export CSV</Button>
      <Button variant="secondary" size="sm" onClick={() => exp.run("xlsx")} busy={exp.busy}>Export XLSX</Button>
    </>}>
      <ErrorBox error={exp.error} />
      {q.loading && !q.data ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : rows.length === 0 ? <Empty title="No transactions">Transactions appear once statements, ledgers or tax statements are processed.</Empty> : (
        <>
          <p className="mb-2 text-sm text-slate-700">Shown: credits <span className="num font-medium">{formatINR(cr)}</span> · debits <span className="num font-medium">{formatINR(dr)}</span> <span className="text-xs text-slate-500">(sum of the rows below; click any row amount for its source)</span></p>
          <Table head={["Date", "Source", "Description", "Counterparty", "Ref / section", "Debit", "Credit", "Balance", "Tax", "Account", "Evidence"]} caption="Transactions">
            {rows.map((t) => {
              const ev = { refType: "transaction" as const, refId: t.id, label: t.description || "Transaction", engagementId: e.id };
              return (
                <tr key={t.id} className={t.superseded ? "opacity-50" : ""}>
                  <td className={`${td} whitespace-nowrap`}><EvidenceLink ev={ev}>{fmtDate(t.txn_date)}</EvidenceLink></td>
                  <td className={td}><Badge>{t.source_kind}</Badge>{t.superseded && <Badge tone="violet" className="ml-1">superseded</Badge>}</td>
                  <td className={`${td} max-w-72`}><EvidenceLink ev={ev}>{t.description || "—"}</EvidenceLink></td>
                  <td className={td}>{t.counterparty ?? "—"}{t.tax_id && <span className="block font-mono text-xs text-slate-600">{t.tax_id}</span>}</td>
                  <td className={td}>{t.reference ?? "—"}{t.section && <span className="block text-xs text-slate-600">{t.section}</span>}</td>
                  <td className={`${td} text-right`}>{t.direction === "dr" ? <Amount paise={t.amount_paise} ev={ev} /> : ""}</td>
                  <td className={`${td} text-right`}>{t.direction === "cr" ? <Amount paise={t.amount_paise} ev={ev} /> : ""}</td>
                  <td className={`${td} text-right`}>{t.balance_paise !== null ? <Amount paise={t.balance_paise} ev={ev} /> : "—"}</td>
                  <td className={`${td} text-right`}>{t.tax_paise !== null ? <Amount paise={t.tax_paise} ev={ev} /> : "—"}</td>
                  <td className={td}><AccountCell t={t} canEdit={can("write")} onSaved={(n) => q.setData((p) => (p ?? []).map((x) => (x.id === n.id ? { ...x, ...n } : x)))} /></td>
                  <td className={`${td} text-xs text-slate-600`}><span className="block max-w-48 truncate" title={t.document_name ?? ""}>{t.document_name ?? "—"}</span>{t.page_no ? `p.${t.page_no}` : `row ${t.row_index + 1}`} · {t.parser_version}</td>
                </tr>
              );
            })}
          </Table>
        </>
      )}
    </Card>
  );
}

function AccountCell({ t, canEdit, onSaved }: { t: Transaction; canEdit: boolean; onSaved: (t: Transaction) => void }) {
  const [edit, setEdit] = useState(false);
  const [code, setCode] = useState(t.account_code ?? "");
  const [reason, setReason] = useState("");
  const save = useAction(async () => { onSaved(await api.recon.updateTransaction(t.id, { account_code: code || null, reason })); setEdit(false); setReason(""); });
  if (!edit) return <span>{t.account_code ?? <span className="text-slate-500">—</span>}{canEdit && <button className="ml-1 text-xs text-brand underline" onClick={() => setEdit(true)}>edit</button>}</span>;
  return (
    <form className="flex min-w-56 flex-col gap-1" onSubmit={(ev) => { ev.preventDefault(); void save.run(); }}>
      <label className="sr-only" htmlFor={`ac-${t.id}`}>Account code</label>
      <Input id={`ac-${t.id}`} value={code} onChange={(ev) => setCode(ev.target.value)} className="py-1 text-xs" />
      <label className="sr-only" htmlFor={`rs-${t.id}`}>Reason</label>
      <Input id={`rs-${t.id}`} placeholder="Reason (required)" value={reason} onChange={(ev) => setReason(ev.target.value)} className="py-1 text-xs" />
      <div className="flex gap-1"><Button size="sm" type="submit" busy={save.busy} disabled={!reason}>Save</Button><Button size="sm" variant="ghost" type="button" onClick={() => setEdit(false)}>Cancel</Button></div>
      <p className="text-[11px] text-slate-600">Amounts can’t be edited here.</p>
      <ErrorBox error={save.error} />
    </form>
  );
}
