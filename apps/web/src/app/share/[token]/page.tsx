"use client";
import { use } from "react";
import Link from "next/link";
import { formatINR, type PublicShare } from "@taxai/shared-ts";
import { Logo } from "@/components/public-shell";
import { Badge, ErrorBox, Loading, Stat, StatusChip, Table, td, fmtDate, fmtDateTime, humanize } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";

/** Redacted, expiring, revocable shared exception summary (F-060). Read-only, never indexed. */
export default function SharePage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = use(params);
  const q = useQuery<PublicShare>(() => api.platform.publicShare(token), [token]);
  const gone = q.error instanceof ApiError && [404, 410].includes(q.error.status);
  const d = q.data;
  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white"><div className="mx-auto flex max-w-4xl items-center justify-between px-4 py-3">
        <Logo />
        <Badge tone="violet">Read-only shared summary</Badge>
      </div></header>
      <main id="main" className="mx-auto max-w-4xl space-y-5 px-4 py-8">
        {q.loading && <Loading />}
        {gone && <div className="rounded-lg border border-slate-200 bg-white p-6"><h1 className="text-lg font-semibold">This link has expired or was revoked</h1><p className="mt-1 text-sm text-slate-700">Ask the firm that shared it for a new link.</p></div>}
        {q.error && !gone ? <ErrorBox error={q.error} /> : null}
        {d && (
          <>
            <div>
              <h1 className="text-2xl font-semibold text-slate-900">Exception summary · FY {d.engagement.financial_year}</h1>
              <p className="text-sm text-slate-700">Shared by {d.shared_by} · {humanize(d.engagement.engagement_type)} · {d.engagement.tax_law}</p>
              <p className="mt-1 text-xs text-slate-600">{d.label} This link expires {fmtDateTime(d.expires_at)}.</p>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <Stat label="Exceptions" value={String(d.totals.exceptions)} />
              <Stat label="Still open" value={String(d.totals.open)} tone={d.totals.open ? "amber" : "green"} />
              <Stat label="Amount involved" value={formatINR(d.totals.amount_paise)} />
            </div>
            {Object.keys(d.by_kind).length > 0 && (
              <section className="rounded-lg border border-slate-200 bg-white p-5"><h2 className="mb-2 font-semibold">By type</h2>
                <Table head={["Type", "Count", "Open", "Amount"]}>
                  {Object.entries(d.by_kind).map(([k, v]) => <tr key={k}><td className={td}>{humanize(k)}</td><td className={`${td} num`}>{v.count}</td><td className={`${td} num`}>{v.open}</td><td className={`${td} num text-right`}>{formatINR(v.amount_paise)}</td></tr>)}
                </Table>
              </section>
            )}
            {d.exceptions.length > 0 && (
              <section className="rounded-lg border border-slate-200 bg-white p-5"><h2 className="mb-2 font-semibold">Exceptions</h2>
                <Table head={["Ref", "Type", "Reconciliation", "Date", "Severity", "Amount", "Status"]}>
                  {d.exceptions.map((x) => <tr key={x.ref}><td className={`${td} font-mono text-xs`}>{x.ref}</td><td className={td}>{humanize(x.kind)}</td><td className={td}>{humanize(x.reconciliation)}</td><td className={td}>{fmtDate(x.txn_date)}</td><td className={td}><StatusChip status={x.severity} /></td><td className={`${td} num text-right`}>{formatINR(x.amount_paise)}</td><td className={td}><StatusChip status={x.status} />{x.disposition && <span className="ml-1 text-xs text-slate-600">{humanize(x.disposition)}</span>}</td></tr>)}
                </Table>
              </section>
            )}
            {d.reconciliations.length > 0 && (
              <p className="text-xs text-slate-600">Reconciliations: {d.reconciliations.map((r) => `${humanize(r.kind)} (rule pack ${r.rule_pack}, engine ${r.engine_version}, ${fmtDateTime(r.created_at)})`).join("; ")}</p>
            )}
            <section className="rounded-lg border border-slate-200 bg-white p-5 text-sm">
              <p className="font-medium text-slate-900">{d.cta.text}</p>
              <Link href="/#try" className="mt-1 inline-block font-medium text-brand underline">Try the 3-step sample (no signup)</Link>
            </section>
          </>
        )}
      </main>
    </div>
  );
}
