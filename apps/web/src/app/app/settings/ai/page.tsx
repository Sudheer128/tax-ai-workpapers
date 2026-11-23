"use client";
import { useEffect, useState } from "react";
import type { AIRoute, AIUsage, EvalResult } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { AutoResult } from "@/components/auto-table";
import { Badge, Button, Card, ErrorBox, Input, Loading, Table, Toggle, td } from "@/components/ui";

/** AI controls (F-052, AI-12, F-057): firm switch, routing table, metering and eval results. */
export default function AiSettings() {
  const { me, can, reload } = useSession();
  const admin = can("admin");
  const [enabled, setEnabled] = useState(me.firm.settings.ai_enabled !== false);
  const toggle = useAction(async (v: boolean) => { await api.firm.updateSettings({ ai_enabled: v }); setEnabled(v); await reload(); });
  const routes = useQuery<AIRoute[]>(() => api.ai.routes(), []);
  const usage = useQuery<AIUsage>(() => api.ai.usage(), []);
  const evals = useQuery<EvalResult>(() => api.review.evalsLatest(), []);
  const [draft, setDraft] = useState<AIRoute[]>([]);
  useEffect(() => { if (routes.data) setDraft(routes.data); }, [routes.data]);
  const save = useAction(async () => routes.setData(await api.ai.setRoutes(draft)));
  const runEvals = useAction(async () => evals.setData(await api.review.evalsRun()));
  const dirty = JSON.stringify(draft) !== JSON.stringify(routes.data ?? []);

  return (
    <>
      <Card title="AI processing">
        <Toggle label="Enable AI for this firm" description="When off, no document content is sent to any model. Deterministic extraction, matching and exports keep working." checked={enabled} disabled={!admin || toggle.busy} onChange={(v) => toggle.run(v)} />
        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700">
          <li>Every call goes through the firm’s AI gateway: personal identifiers are redacted first and only approved providers can be used.</li>
          <li>Providers are contracted not to train on your data. Logs keep metadata only (task, model, tokens, cost), not content.</li>
          <li>All AI output is labelled <strong>AI draft</strong> and never changes a computed amount.</li>
        </ul>
        <ErrorBox error={toggle.error} />
      </Card>
      <Card title="Routing table (AI-12)" actions={admin && <Button size="sm" onClick={() => save.run()} busy={save.busy} disabled={!dirty}>Save routes</Button>}>
        <p className="mb-2 text-sm text-slate-700">Which approved model handles each task. Route changes need eval evidence; scores are from the latest eval run.</p>
        {routes.loading ? <Loading /> : routes.error ? <ErrorBox error={routes.error} /> : (
          <Table head={["Task", "Provider", "Model", "Eval score", "Enabled"]} caption="AI routes">
            {draft.map((r, i) => (
              <tr key={r.task}>
                <td className={`${td} font-mono text-xs`}>{r.task}</td>
                <td className={td}>{admin ? <><label className="sr-only" htmlFor={`p-${i}`}>Provider for {r.task}</label><Input id={`p-${i}`} className="py-1 text-xs" value={r.provider} onChange={(ev) => setDraft(draft.map((x, j) => (j === i ? { ...x, provider: ev.target.value } : x)))} /></> : r.provider}</td>
                <td className={td}>{admin ? <><label className="sr-only" htmlFor={`m-${i}`}>Model for {r.task}</label><Input id={`m-${i}`} className="py-1 text-xs" value={r.model} onChange={(ev) => setDraft(draft.map((x, j) => (j === i ? { ...x, model: ev.target.value } : x)))} /></> : r.model}</td>
                <td className={`${td} num`}>{r.eval_score ?? "—"}</td>
                <td className={td}>{admin ? <input type="checkbox" aria-label={`Enable ${r.task}`} checked={r.enabled !== false} onChange={(ev) => setDraft(draft.map((x, j) => (j === i ? { ...x, enabled: ev.target.checked } : x)))} /> : <Badge tone={r.enabled !== false ? "green" : "slate"}>{r.enabled !== false ? "on" : "off"}</Badge>}</td>
              </tr>
            ))}
          </Table>
        )}
        <ErrorBox error={save.error} />
      </Card>
      <Card title="Usage & cost meter">
        {usage.loading ? <Loading /> : usage.error ? <ErrorBox error={usage.error} /> : usage.data && <AutoResult data={usage.data} />}
      </Card>
      <Card title="Evaluation harness (F-057)" actions={admin && <Button size="sm" variant="secondary" onClick={() => runEvals.run()} busy={runEvals.busy}>Run evals</Button>}>
        <p className="mb-2 text-sm text-slate-700">Gold-set field accuracy, citation validity and hallucination checks. Releases are blocked when critical-field thresholds fail.</p>
        {evals.loading ? <Loading /> : evals.error ? <ErrorBox error={evals.error} /> : evals.data && <AutoResult data={evals.data} />}
        <ErrorBox error={runEvals.error} />
      </Card>
    </>
  );
}
