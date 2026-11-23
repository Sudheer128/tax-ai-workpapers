"use client";
import type { BillingPlan, BillingUsage } from "@taxai/shared-ts";
import { formatINR } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { AutoResult } from "@/components/auto-table";
import { Button, Card, ErrorBox, Loading, Progress, Stat, Table, fmtDate, td, humanize } from "@/components/ui";

/** Usage metering and billing (F-055): credits, per-unit costs and limits, visible before uploading. */
export default function Billing() {
  const { can } = useSession();
  const usage = useQuery<BillingUsage>(() => api.platform.billingUsage(), []);
  const plan = useQuery<BillingPlan>(() => api.platform.billingPlan(), []);
  const checkout = useAction(async () => { const r = await api.platform.checkout({}); if (r.url && /^https:\/\//.test(r.url)) window.location.assign(r.url); return r; });
  const u = usage.data;
  const used = u?.credits_used ?? 0;
  const incl = u?.credits_included ?? plan.data?.credits_included ?? 0;

  return (
    <>
      <Card title="Credits">
        {usage.loading ? <Loading /> : usage.error ? <ErrorBox error={usage.error} /> : u && (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Remaining" value={u.credits_remaining ?? "—"} tone={(u.credits_remaining ?? 1) <= 0 ? "red" : "green"} />
              <Stat label="Used this period" value={used} />
              <Stat label="Included in plan" value={incl || "—"} />
              <Stat label="Period" value={<span className="text-base">{fmtDate(u.period_start)} – {fmtDate(u.period_end)}</span>} />
            </div>
            {incl > 0 && <Progress value={used / incl} label="Credits used" />}
            {u.by_kind && (
              <Table head={["Usage", "Credits"]} caption="Usage by kind">
                {Object.entries(u.by_kind).map(([k, v]) => <tr key={k}><td className={td}>{humanize(k)}</td><td className={`${td} num`}>{v}</td></tr>)}
              </Table>
            )}
          </div>
        )}
      </Card>
      <Card title="Plan & pricing" actions={can("admin") && <Button onClick={() => checkout.run()} busy={checkout.busy}>Buy credits / upgrade</Button>}>
        {plan.loading ? <Loading /> : plan.error ? <ErrorBox error={plan.error} /> : plan.data && (
          <div className="space-y-3 text-sm">
            <p className="text-base font-semibold">{plan.data.name ?? plan.data.code}{plan.data.price_paise !== undefined && <span className="ml-2 font-normal">{formatINR(plan.data.price_paise)} / month</span>}</p>
            {plan.data.credit_costs && <div><p className="font-medium">What costs credits</p><ul className="list-disc pl-5">{Object.entries(plan.data.credit_costs).map(([k, v]) => <li key={k}>{humanize(k)}: {v} credit{v === 1 ? "" : "s"}</li>)}</ul></div>}
            {plan.data.limits && <div><p className="font-medium">Limits</p><ul className="list-disc pl-5">{Object.entries(plan.data.limits).map(([k, v]) => <li key={k}>{humanize(k)}: {v}</li>)}</ul></div>}
            <details><summary className="cursor-pointer text-slate-700">All plan details</summary><AutoResult data={plan.data} /></details>
          </div>
        )}
        <ErrorBox error={checkout.error} />
      </Card>
    </>
  );
}
