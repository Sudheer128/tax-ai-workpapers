"use client";
import { use } from "react";
import Link from "next/link";
import { formatINR, type PublicShare } from "@taxai/shared-ts";
import { Logo } from "@/components/public-shell";
import { Badge, ErrorBox, KeyValues, Loading, StatusChip, Table, td, fmtDateTime, humanize } from "@/components/ui";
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
        {d?.firm?.logo_url ? /* eslint-disable-next-line @next/next/no-img-element */ <img src={d.firm.logo_url} alt={d.firm.name ?? "Firm logo"} className="h-8" /> : <Logo />}
        <Badge tone="violet">Read-only shared summary</Badge>
      </div></header>
      <main id="main" className="mx-auto max-w-4xl space-y-5 px-4 py-8">
        {q.loading && <Loading />}
        {gone && <div className="rounded-lg border border-slate-200 bg-white p-6"><h1 className="text-lg font-semibold">This link has expired or was revoked</h1><p className="mt-1 text-sm text-slate-700">Ask the firm that shared it for a new link.</p></div>}
        {q.error && !gone ? <ErrorBox error={q.error} /> : null}
        {d && (
          <>
            <div>
              <h1 className="text-2xl font-semibold text-slate-900">{d.engagement?.name ?? "Engagement summary"}</h1>
              <p className="text-sm text-slate-700">{[d.firm?.name && `Shared by ${d.firm.name}`, d.engagement?.financial_year && `FY ${d.engagement.financial_year}`, d.engagement?.tax_law].filter(Boolean).join(" · ")}</p>
              <p className="mt-1 text-xs text-slate-600">Personal identifiers are redacted. {d.expires_at && <>This link expires {fmtDateTime(d.expires_at)}.</>}</p>
            </div>
            {d.completeness && (
              <section className="rounded-lg border border-slate-200 bg-white p-5">
                <h2 className="font-semibold">Evidence completeness: <span className="num">{Math.round(d.completeness.score)}%</span></h2>
                <KeyValues data={{ matched: d.completeness.components.matched, reviewed: d.completeness.components.reviewed, unreviewed: d.completeness.components.unreviewed, missing: d.completeness.components.missing }} />
              </section>
            )}
            {d.summary && <section className="rounded-lg border border-slate-200 bg-white p-5"><h2 className="mb-2 font-semibold">Summary</h2><KeyValues data={d.summary} format={(k, v) => (k.endsWith("_paise") && typeof v === "number" ? formatINR(v) : typeof v === "object" ? JSON.stringify(v) : String(v ?? "—"))} /></section>}
            {!!d.exceptions?.length && (
              <section className="rounded-lg border border-slate-200 bg-white p-5"><h2 className="mb-2 font-semibold">Exceptions</h2>
                <Table head={["Type", "Severity", "Amount", "Status"]}>
                  {d.exceptions.map((x, i) => <tr key={i}><td className={td}>{humanize(x.kind)}</td><td className={td}><StatusChip status={x.severity ?? null} /></td><td className={`${td} num`}>{x.amount_paise === null || x.amount_paise === undefined ? "redacted" : formatINR(x.amount_paise)}</td><td className={td}><StatusChip status={x.status ?? null} /></td></tr>)}
                </Table>
              </section>
            )}
            <section className="rounded-lg border border-slate-200 bg-white p-5 text-sm">
              <p className="font-medium text-slate-900">Prepared with Evidenced — workpapers where every number links to its source.</p>
              <Link href="/#try" className="mt-1 inline-block font-medium text-brand underline">Try the 3-step sample (no signup)</Link>
            </section>
          </>
        )}
      </main>
    </div>
  );
}
