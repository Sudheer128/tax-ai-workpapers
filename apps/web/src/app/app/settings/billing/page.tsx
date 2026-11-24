"use client";
import { useState } from "react";
import { formatINR, type BillingPlan, type BillingPlans, type BillingUsage, type CheckoutOut, type UsageEvent } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Loading, Progress, Stat, Table, fmtDate, fmtDateTime, td, humanize } from "@/components/ui";

/** Usage metering and billing (F-055): credits, per-unit costs and limits, visible before uploading. */
export default function Billing() {
  const { can } = useSession();
  const plan = useQuery<BillingPlan>(() => api.platform.billingPlan(), []);
  const usage = useQuery<BillingUsage>(() => api.platform.billingUsage(), []);
  const catalogue = useQuery<BillingPlans>(() => api.platform.billingPlans(), []);
  const events = useQuery<UsageEvent[]>(() => api.platform.billingEvents(undefined, 50), []);
  const [order, setOrder] = useState<CheckoutOut | null>(null);
  const checkout = useAction(async (b: { plan_code?: string; pack_code?: string }) => setOrder(await api.platform.checkout(b)));
  const p = plan.data;

  return (
    <>
      <Card title="Credits">
        {plan.loading ? <Loading /> : plan.error ? <ErrorBox error={plan.error} /> : p && (
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Remaining" value={p.remaining_credits} tone={p.remaining_credits <= 0 ? "red" : "green"} hint={`about ${p.files_you_can_upload} more files`} />
              <Stat label="Used this period" value={p.used_credits} />
              <Stat label="Allowance" value={p.allowance} hint={`${p.monthly_credits} monthly + ${p.extra_credits} extra`} />
              <Stat label="Period" value={<span className="text-base">{fmtDate(p.period_start)} – {fmtDate(p.period_end)}</span>} />
            </div>
            <Progress value={p.allowance ? p.used_credits / p.allowance : 0} label="Credits used" />
            <p className="text-sm text-slate-700">What costs credits: {Object.entries(p.credit_rates).map(([k, v]) => `${humanize(k)} ${v}`).join(" · ")}. Every file needs at least {p.min_credits_per_file} credits.</p>
          </div>
        )}
      </Card>
      <Card title="Usage by kind">
        {usage.loading ? <Loading /> : usage.error ? <ErrorBox error={usage.error} /> : usage.data && (
          <Table head={["Usage", "Events", "Quantity", "Credits"]} caption="Usage by kind">
            {Object.entries(usage.data.by_kind).map(([k, v]) => <tr key={k}><td className={td}>{humanize(k)}</td><td className={`${td} num`}>{v.events}</td><td className={`${td} num`}>{v.quantity}</td><td className={`${td} num`}>{v.credits}</td></tr>)}
            <tr><td className={`${td} font-semibold`}>Total</td><td className={`${td} num`}>{usage.data.total_events}</td><td className={td} /><td className={`${td} num font-semibold`}>{usage.data.total_credits}</td></tr>
          </Table>
        )}
        {(events.data ?? []).length > 0 && (
          <details className="mt-3 text-sm"><summary className="cursor-pointer">Recent metered events</summary>
            <Table head={["When", "Kind", "Quantity", "Credits"]}>{events.data!.slice(-50).reverse().map((ev) => <tr key={ev.id}><td className={td}>{fmtDateTime(ev.at)}</td><td className={td}>{humanize(ev.kind)}</td><td className={`${td} num`}>{ev.quantity}</td><td className={`${td} num`}>{ev.credits}</td></tr>)}</Table>
          </details>
        )}
      </Card>
      <Card title={`Plan & pricing${p ? ` — current: ${p.plan.name}` : ""}`}>
        {catalogue.loading ? <Loading /> : catalogue.error ? <ErrorBox error={catalogue.error} /> : catalogue.data && (
          <div className="space-y-4 text-sm">
            <div className="grid gap-3 md:grid-cols-4">
              {Object.entries(catalogue.data.plans).map(([code, pl]) => (
                <div key={code} className="rounded border border-slate-200 p-3">
                  <p className="font-semibold">{pl.name} {p?.plan_code === code && <Badge tone="green">current</Badge>}</p>
                  <p className="num">{pl.price_paise ? `${formatINR(pl.price_paise)} / month` : "Free"}</p>
                  <p className="text-xs text-slate-600">{pl.monthly_credits} credits · {pl.seats} seats</p>
                  {can("admin") && pl.price_paise > 0 && p?.plan_code !== code && <Button className="mt-2" size="sm" onClick={() => checkout.run({ plan_code: code })} busy={checkout.busy}>Upgrade</Button>}
                </div>
              ))}
            </div>
            <div className="flex flex-wrap gap-3">
              {Object.entries(catalogue.data.credit_packs).map(([code, pk]) => (
                <div key={code} className="flex items-center gap-2 rounded border border-slate-200 px-3 py-2">
                  <span>{pk.name} · <span className="num">{formatINR(pk.price_paise)}</span></span>
                  {can("admin") && <Button size="sm" variant="secondary" onClick={() => checkout.run({ pack_code: code })} busy={checkout.busy}>Buy</Button>}
                </div>
              ))}
            </div>
            <p className="text-xs text-slate-600">Prices in {catalogue.data.currency}, incl. of nothing else; GST is added on the invoice.</p>
          </div>
        )}
        <ErrorBox error={checkout.error} />
        {order && (
          <div role="status" className="mt-3 rounded border border-blue-200 bg-blue-50 p-3 text-sm text-blue-950">
            Order <span className="font-mono">{order.order_id}</span> created for {order.name} ({formatINR(order.amount_paise)}). Complete payment in Razorpay Checkout with key <span className="font-mono">{order.key_id}</span>{order.mode !== "live" && <> — the gateway is in <strong>{order.mode}</strong> mode, so no real charge is made</>}. Credits are added when Razorpay confirms the payment.
          </div>
        )}
      </Card>
    </>
  );
}
