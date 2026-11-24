"use client";
import { useEffect, useState } from "react";
import type { AIRoutes, AISettings, AIUsage, EvalRun } from "@taxai/shared-ts";
import { ApiError, api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Input, Loading, Stat, Table, TextField, Toggle, fmtDateTime, humanize, td } from "@/components/ui";

/** AI controls (F-052, AI-12, F-057): firm switch, provider consent, routing table, metering and eval results. */
export default function AiSettings() {
  const { can, reload } = useSession();
  const admin = can("admin");
  const settings = useQuery<AISettings>(() => api.ai.settings(), []);
  const routes = useQuery<AIRoutes>(() => api.ai.routes(), []);
  const usage = useQuery<AIUsage>(() => api.ai.usage(), []);
  const evals = useQuery<EvalRun>(() => api.review.evalsLatest(), []);
  const update = useAction(async (b: Parameters<typeof api.ai.updateSettings>[0]) => { settings.setData(await api.ai.updateSettings(b)); await reload(); await routes.reload(); });
  const runEvals = useAction(async () => evals.setData(await api.review.evalsRun()));
  const s = settings.data;

  return (
    <>
      <Card title="AI processing">
        {settings.loading ? <Loading /> : settings.error ? <ErrorBox error={settings.error} /> : s && (
          <div className="space-y-3">
            <Toggle label="Enable AI for this firm" description="When off, no document content is sent to any model. Deterministic extraction, matching and exports keep working." checked={s.ai_enabled} disabled={!admin || update.busy} onChange={(v) => update.run({ ai_enabled: v })} />
            {s.forced_offline && <p className="rounded bg-slate-100 px-2 py-1 text-sm text-slate-800">This deployment runs AI <strong>offline</strong> (deterministic rules, no model calls), whatever the routes below say.</p>}
            <div className="text-sm">
              <p className="font-medium">Third-party providers</p>
              <p className="text-slate-700">Allowed: {s.allowed_providers.map((p) => s.providers[p]?.label ?? p).join(", ") || "none"}. Consent {s.consent.accepted ? <Badge tone="green">accepted (v{s.consent_version})</Badge> : <Badge tone="amber">not accepted</Badge>}</p>
              {admin && !s.consent.accepted && <Button className="mt-2" size="sm" variant="secondary" onClick={() => update.run({ accept_terms: true, consent_version: s.consent_version })} busy={update.busy}>Accept data-handling terms (v{s.consent_version})</Button>}
            </div>
            <details className="text-sm"><summary className="cursor-pointer font-medium">How your data is handled</summary>
              <dl className="mt-2 space-y-1">{Object.entries(s.data_handling).filter(([, v]) => typeof v === "string").map(([k, v]) => <div key={k}><dt className="text-xs font-semibold uppercase text-slate-600">{humanize(k)}</dt><dd className="text-slate-800">{String(v)}</dd></div>)}</dl>
            </details>
          </div>
        )}
        <ErrorBox error={update.error} />
      </Card>
      <RoutesCard routes={routes} admin={admin} />
      <Card title="Usage & cost meter (last 30 days)">
        {usage.loading ? <Loading /> : usage.error ? <ErrorBox error={usage.error} /> : usage.data && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Calls" value={usage.data.totals.calls} />
              <Stat label="Input tokens" value={usage.data.totals.input_tokens} />
              <Stat label="Output tokens" value={usage.data.totals.output_tokens} />
              <Stat label="Cost (USD)" value={(usage.data.totals.cost_micros / 1_000_000).toFixed(4)} hint="metered in micro-dollars" />
            </div>
            <Table head={["Task", "Calls", "Input tokens", "Output tokens"]} caption="Usage by task">
              {Object.entries(usage.data.by_task).map(([k, v]) => <tr key={k}><td className={`${td} font-mono text-xs`}>{k}</td><td className={`${td} num`}>{v.calls}</td><td className={`${td} num`}>{v.input_tokens}</td><td className={`${td} num`}>{v.output_tokens}</td></tr>)}
            </Table>
            <p className="text-xs text-slate-600">By route: {Object.entries(usage.data.by_route).map(([k, v]) => `${k} ${v.calls}`).join(" · ")}. Logs keep metadata only (task, route, model, tokens, latency, redaction count), never content.</p>
          </div>
        )}
      </Card>
      <Card title="Evaluation harness (F-057)" actions={admin && <Button size="sm" variant="secondary" onClick={() => runEvals.run()} busy={runEvals.busy}>Run evals</Button>}>
        <p className="mb-2 text-sm text-slate-700">Gold-set field accuracy, citation validity and hallucination checks. Releases are blocked when critical-field thresholds fail.</p>
        {evals.loading ? <Loading /> : evals.error ? (evals.error instanceof ApiError && evals.error.status === 404 ? <p className="text-sm text-slate-600">No eval runs yet.</p> : <ErrorBox error={evals.error} />) : evals.data && (
          <div className="space-y-2 text-sm">
            <p>{evals.data.passed ? <Badge tone="green">passed</Badge> : <Badge tone="red">failed</Badge>} pack <span className="font-mono">{evals.data.pack}</span> · engine {evals.data.engine_version} · {fmtDateTime(evals.data.created_at)}</p>
            <Table head={["Metric", "Value", "Threshold"]} caption="Eval metrics">
              {Object.entries(evals.data.metrics).map(([k, v]) => <tr key={k}><td className={td}>{humanize(k)}</td><td className={`${td} num`}>{v ?? "—"}</td><td className={`${td} num`}>{evals.data!.thresholds[k] ?? "—"}</td></tr>)}
            </Table>
            {evals.data.failures.length > 0 && <p className="text-red-800">{evals.data.failures.length} failures · {evals.data.regressions.length} regressions vs baseline</p>}
          </div>
        )}
        <ErrorBox error={runEvals.error} />
      </Card>
    </>
  );
}

function RoutesCard({ routes, admin }: { routes: ReturnType<typeof useQuery<AIRoutes>>; admin: boolean }) {
  const [order, setOrder] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  useEffect(() => {
    if (routes.data) setOrder(Object.fromEntries(Object.entries(routes.data.tasks).map(([t, r]) => [t, r.routes.map((x) => x.provider).join(", ")])));
  }, [routes.data]);
  const original = routes.data ? Object.fromEntries(Object.entries(routes.data.tasks).map(([t, r]) => [t, r.routes.map((x) => x.provider).join(", ")])) : {};
  const changed = Object.keys(order).filter((t) => order[t] !== original[t]);
  const save = useAction(async () => {
    const tasks = Object.fromEntries(changed.map((t) => [t, { routes: order[t].split(/[\s,]+/).filter(Boolean) }]));
    routes.setData(await api.ai.setRoutes({ tasks, reason }));
    setReason("");
  });
  return (
    <Card title="Routing table (AI-12)">
      <p className="mb-2 text-sm text-slate-700">Which approved providers handle each task, in order. A route is used only when approved and available; the offline rules engine is always the last fallback.</p>
      {routes.loading ? <Loading /> : routes.error ? <ErrorBox error={routes.error} /> : routes.data && (
        <Table head={["Task", "Effort / max tokens", "Configured routes", "Effective order"]} caption="AI routes">
          {Object.entries(routes.data.tasks).map(([t, r]) => (
            <tr key={t}>
              <td className={`${td} font-mono text-xs`}>{t}</td>
              <td className={`${td} text-xs`}>{r.effort} · {r.max_tokens}{r.stream ? " · streams" : ""}</td>
              <td className={td}>
                {admin ? <><label className="sr-only" htmlFor={`r-${t}`}>Providers for {t}</label><Input id={`r-${t}`} className="py-1 text-xs" value={order[t] ?? ""} onChange={(ev) => setOrder({ ...order, [t]: ev.target.value })} /></> : null}
                <span className="mt-1 flex flex-wrap gap-1">{r.routes.map((x) => <Badge key={x.provider} tone={x.approved && x.available ? "green" : "slate"} title={`eval score ${x.eval_score ?? "—"}`}>{x.provider}{!x.approved ? " · not approved" : !x.available ? " · unavailable" : ""}</Badge>)}</span>
              </td>
              <td className={`${td} font-mono text-xs`}>{r.effective_order.join(" → ")}</td>
            </tr>
          ))}
        </Table>
      )}
      {admin && changed.length > 0 && (
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(ev) => { ev.preventDefault(); void save.run(); }}>
          <div className="min-w-64 flex-1"><TextField label={`Reason for changing ${changed.length} route(s) (audited)`} value={reason} onChange={(ev) => setReason(ev.target.value)} required /></div>
          <Button type="submit" busy={save.busy} disabled={reason.trim().length < 3}>Save routes</Button>
        </form>
      )}
      <ErrorBox error={save.error} />
    </Card>
  );
}
