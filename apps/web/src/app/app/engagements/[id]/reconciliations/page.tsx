"use client";
import { useState } from "react";
import Link from "next/link";
import { RECON_KINDS, formatINR, type Match, type ReconAvailability, type ReconKind, type ReconRun, type RulePack, type Transaction } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Amount } from "@/components/evidence";
import { Badge, Button, Card, Empty, ErrorBox, Loading, Table, td, fmtDate, fmtDateTime } from "@/components/ui";

export default function Reconciliations() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const runs = useQuery<ReconRun[]>(() => api.recon.runs(e.id), [e.id]);
  const packs = useQuery<RulePack[]>(() => api.recon.rulePacks(), []);
  // Which kinds the documents held now can support; the rest say what to upload instead of raising noise.
  const avail = useQuery<ReconAvailability[]>(() => api.recon.available(e.id), [e.id]);
  const [running, setRunning] = useState<ReconKind | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [sel, setSel] = useState<string | null>(null);
  const base = `/app/engagements/${e.id}`;

  async function run(kind: ReconKind) {
    setRunning(kind); setErr(null);
    try { const r = await api.recon.run(e.id, kind); runs.setData((p) => [r, ...(p ?? [])]); setSel(r.id); }
    catch (x) { setErr(x); void avail.reload(); } finally { setRunning(null); }
  }
  const latest = (kind: ReconKind) => (runs.data ?? []).filter((r) => r.kind === kind).sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  const selected = (runs.data ?? []).find((r) => r.id === sel);
  const pack = (packs.data ?? []).find((p) => p.tax_year === e.financial_year);
  const label = (kind: ReconKind) => RECON_KINDS.find((k) => k.kind === kind)?.label ?? kind;
  const kinds = [...(avail.data ?? [])].sort((a, b) => Number(b.ready) - Number(a.ready));

  return (
    <div className="space-y-5">
      <Card title="Run a reconciliation" actions={pack && <span className="text-xs text-slate-700" title={pack.approval_note ?? undefined}>Rule pack <span className="font-mono">{pack.code}</span> v{pack.version} <Badge tone={pack.status === "approved" ? "green" : "amber"}>{pack.status}{pack.sme_approval_required ? " · SME approval pending" : ""}</Badge></span>}>
        <p className="mb-3 text-sm text-slate-700">Matching is deterministic (exact, then tolerance by the year’s rule pack). Re-running on the same inputs gives the same result and the same exception ids.</p>
        {avail.loading && !avail.data ? <Loading /> : avail.error ? <ErrorBox error={avail.error} /> : (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {kinds.map(({ kind, ready, missing }) => {
              const l = latest(kind);
              return (
                <div key={kind} className={`rounded-md border p-3 ${ready ? "border-slate-200" : "border-dashed border-slate-200 bg-slate-50"}`} aria-disabled={!ready || undefined}>
                  <p className={`text-sm font-semibold ${ready ? "text-slate-900" : "text-slate-600"}`}>{label(kind)}</p>
                  {l ? <p className="mt-1 text-xs text-slate-700">Last run {fmtDateTime(l.created_at)}<br /><button className="underline" onClick={() => setSel(l.id)}>{l.summary.matched} matched</button> · <Link className="underline" href={`${base}/exceptions?recon_kind=${kind}`}>{l.summary.exceptions_open} open of {l.summary.exceptions} exceptions</Link></p> : ready && <p className="mt-1 text-xs text-slate-600">Not run yet</p>}
                  {ready
                    ? can("write") && <Button className="mt-2" size="sm" onClick={() => run(kind)} busy={running === kind} disabled={!!running}>{l ? "Re-run" : "Run"}</Button>
                    : <p className="mt-1 text-xs text-slate-600"><span className="font-medium">Needs:</span> {missing.join("; ")}</p>}
                </div>
              );
            })}
          </div>
        )}
        <div className="mt-3"><ErrorBox error={err} title="Reconciliation failed" /></div>
      </Card>

      <Card title="Run history">
        {runs.loading ? <Loading /> : runs.error ? <ErrorBox error={runs.error} /> : (runs.data ?? []).length === 0 ? <Empty title="No runs yet" /> : (
          <Table head={["Kind", "When", "Matched", "Exceptions", "Totals (left / right / difference)", "Rule pack / engine", "Input hash", ""]} caption="Reconciliation runs">
            {runs.data!.map((r) => (
              <tr key={r.id} className={r.id === sel ? "bg-blue-50" : ""}>
                <td className={td}>{RECON_KINDS.find((k) => k.kind === r.kind)?.label ?? r.kind}</td>
                <td className={td}>{fmtDateTime(r.created_at)}</td>
                <td className={`${td} num`}><button className="underline" onClick={() => setSel(r.id)}>{r.summary.matched}</button><span className="block text-xs text-slate-600">{r.summary.matched_exact} exact · {r.summary.matched_tolerance} tolerance · {r.summary.matched_manual} manual</span></td>
                <td className={`${td} num`}><Link className="underline" href={`${base}/exceptions?recon_kind=${r.kind}`}>{r.summary.exceptions}</Link><span className="block text-xs text-slate-600">{r.summary.exceptions_open} open · {r.summary.exceptions_resolved} resolved · {r.summary.exceptions_waived} waived</span></td>
                <td className={`${td} text-xs`}>
                  {Object.entries(r.summary.legs).map(([name, leg]) => (
                    <div key={name} className="whitespace-nowrap">{leg.left_label}: <Amount paise={leg.left.total_paise} href={`${base}/transactions`} /> · {leg.right_label}: <Amount paise={leg.right.total_paise} href={`${base}/transactions`} /> · difference <Amount paise={leg.difference_paise} href={`${base}/exceptions?recon_kind=${r.kind}`} /></div>
                  ))}
                </td>
                <td className={`${td} text-xs`}><span className="font-mono">{r.rule_pack}</span><br />engine {r.engine_version}</td>
                <td className={`${td} font-mono text-xs`} title={r.input_hash}>{r.input_hash.slice(0, 12)}…</td>
                <td className={td}><Button size="sm" variant="ghost" onClick={() => setSel(r.id)}>Matches</Button></td>
              </tr>
            ))}
          </Table>
        )}
      </Card>

      {selected && <MatchesCard run={selected} />}
    </div>
  );
}

function MatchesCard({ run }: { run: ReconRun }) {
  const { engagement: e } = useEngagement();
  const m = useQuery<Match[]>(() => api.recon.matches(run.id), [run.id]);
  const side = (t: Transaction | null, id: string) => t ? (
    <span><span className="text-xs text-slate-600">{fmtDate(t.txn_date)} · {t.source_kind}</span><br />{t.description}<br /><Amount paise={t.amount_paise} ev={{ refType: "transaction", refId: t.id, label: t.description, engagementId: e.id }} /></span>
  ) : <Amount paise={null} ev={{ refType: "transaction", refId: id, engagementId: e.id }} />;
  return (
    <Card id="matches" title={`Matches — ${RECON_KINDS.find((k) => k.kind === run.kind)?.label} (${fmtDateTime(run.created_at)})`}>
      {m.loading ? <Loading /> : m.error ? <ErrorBox error={m.error} /> : (m.data ?? []).length === 0 ? <Empty title="No matches in this run" /> : (
        <Table head={["Left", "Right", "Match type", "Amount diff", "Date diff", "Why"]} caption="Matched pairs">
          {m.data!.map((x) => (
            <tr key={x.id}>
              <td className={td}>{side(x.left_txn, x.left_txn_id)}</td>
              <td className={td}>{side(x.right_txn, x.right_txn_id)}</td>
              <td className={td}><Badge tone={x.match_type === "exact" ? "green" : x.match_type === "manual" ? "violet" : "amber"}>{x.match_type}</Badge></td>
              <td className={`${td} num`}>{formatINR(x.diff_paise)}</td>
              <td className={`${td} num`}>{x.date_diff_days ?? 0} d</td>
              <td className={`${td} text-xs text-slate-700`}>{x.explanation ?? "—"}</td>
            </tr>
          ))}
        </Table>
      )}
    </Card>
  );
}
