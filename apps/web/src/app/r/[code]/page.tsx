"use client";
import { use, useEffect } from "react";
import Link from "next/link";
import type { ReferralLanding } from "@taxai/shared-ts";
import { PublicShell } from "@/components/public-shell";
import { DemoTrial } from "@/components/demo-trial";
import { Loading } from "@/components/ui";
import { api } from "@/lib/api";
import { track } from "@/lib/analytics";
import { useQuery } from "@/lib/hooks";

const REFERRAL_KEY = "taxai_referral_code";

/** Referral / partner landing (F-065). Attribution is the code only; rewards never depend on client data. */
export default function ReferralPage({ params }: { params: Promise<{ code: string }> }) {
  const { code } = use(params);
  const q = useQuery<ReferralLanding>(() => api.platform.referral(code), [code]);
  useEffect(() => {
    try { localStorage.setItem(REFERRAL_KEY, code); } catch { /* ignore */ }
    track("referral_view", { code });
  }, [code]);
  const valid = q.data?.valid !== false && !q.error;
  return (
    <PublicShell>
      <div className="mx-auto grid max-w-6xl gap-8 px-4 py-12 lg:grid-cols-2">
        <div>
          {q.loading ? <Loading /> : valid ? (
            <>
              <p className="text-sm font-semibold uppercase tracking-wide text-brand">Invitation</p>
              <h1 className="mt-1 text-3xl font-bold text-slate-900">{q.data?.partner_name || q.data?.firm_name ? `${q.data?.partner_name ?? q.data?.firm_name} invited you to try Evidenced` : "You’ve been invited to try Evidenced"}</h1>
              {q.data?.offer && <p className="mt-3 rounded-md bg-emerald-50 px-3 py-2 text-emerald-900">{q.data.offer}</p>}
            </>
          ) : (
            <>
              <h1 className="text-3xl font-bold text-slate-900">Try Evidenced</h1>
              <p className="mt-2 text-sm text-slate-600">This invitation code isn’t active any more, but you can still try everything below.</p>
            </>
          )}
          <p className="mt-4 text-lg text-slate-700">Upload → Analyze → Export evidenced, reviewer-ready workpapers. Every number links to its source page.</p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Link href={`/signup?ref=${encodeURIComponent(code)}`} className="rounded-md bg-brand px-5 py-3 font-medium text-brand-ink">Create firm account</Link>
            <Link href="/sample-workbook" className="rounded-md border border-slate-300 px-5 py-3 font-medium">Sample workbook</Link>
          </div>
          <p className="mt-4 text-xs text-slate-600">Referral credit is based only on account sign-ups, never on any client’s documents or data.</p>
        </div>
        <DemoTrial />
      </div>
    </PublicShell>
  );
}
