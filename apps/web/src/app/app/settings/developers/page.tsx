"use client";
import { useState, type FormEvent } from "react";
import { API_SCOPES, WEBHOOK_EVENTS, type ApiClient, type Webhook, type WebhookDelivery } from "@taxai/shared-ts";
import { API_URL, api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { Badge, Button, Card, Empty, ErrorBox, Loading, StatusChip, Table, TextField, fmtDateTime, td } from "@/components/ui";

const SCOPES: readonly string[] = API_SCOPES;
const EVENTS: readonly string[] = WEBHOOK_EVENTS;

/** Public API clients and HMAC-signed webhooks (F-048). */
export default function Developers() {
  return (
    <>
      <Card title="API documentation"><p className="text-sm">The versioned public API is at <code>{API_URL}/v1/public/api</code> (send <code>Authorization: Bearer &lt;api key&gt;</code>); OpenAPI docs at <a className="text-brand underline" href={`${API_URL}/docs`} target="_blank" rel="noopener noreferrer">{API_URL}/docs</a>. Send an <code>Idempotency-Key</code> header on writes; requests are rate-limited per client.</p></Card>
      <ApiClients />
      <Webhooks />
    </>
  );
}

function ApiClients() {
  const q = useQuery<ApiClient[]>(() => api.integ.apiClients(), []);
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["engagements:read"]);
  const [secret, setSecret] = useState<ApiClient | null>(null);
  const create = useAction(async () => { const c = await api.integ.createApiClient({ name, scopes }); setSecret(c); q.setData((p) => [c, ...(p ?? [])]); setName(""); });
  const del = useAction(async (id: string) => { await api.integ.deleteApiClient(id); q.setData((p) => (p ?? []).filter((c) => c.id !== id)); });
  return (
    <Card title="API clients">
      <form className="space-y-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void create.run(); }}>
        <TextField label="Client name" value={name} onChange={(ev) => setName(ev.target.value)} required />
        <fieldset><legend className="text-sm font-medium">Scopes (least privilege)</legend>
          <div className="mt-1 flex flex-wrap gap-3">{SCOPES.map((s) => <label key={s} className="flex items-center gap-1 text-sm"><input type="checkbox" checked={scopes.includes(s)} onChange={(ev) => setScopes(ev.target.checked ? [...scopes, s] : scopes.filter((x) => x !== s))} /><code>{s}</code></label>)}</div>
        </fieldset>
        <Button type="submit" busy={create.busy} disabled={!name || !scopes.length}>Create client</Button>
      </form>
      <ErrorBox error={create.error ?? del.error} />
      {secret?.api_key && <div role="alert" className="mt-3 rounded border border-amber-300 bg-amber-50 p-2 text-sm">{secret.note ?? "Copy the key now — it won’t be shown again."}<br />API key <code className="break-all">{secret.api_key}</code><br /><span className="text-xs">Rate limit {secret.rate_limit_per_minute}/min</span></div>}
      <div className="mt-4">{q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).length === 0 ? <Empty title="No API clients" /> : (
        <Table head={["Name", "Key", "Scopes", "Created", "Last used", ""]}>{q.data!.map((c) => <tr key={c.id}><td className={td}>{c.name}</td><td className={`${td} font-mono text-xs`}>{c.key_prefix}…</td><td className={td}>{c.scopes.map((s) => <Badge key={s} className="mr-1">{s}</Badge>)}</td><td className={td}>{fmtDateTime(c.created_at)}</td><td className={td}>{fmtDateTime(c.last_used_at)}</td><td className={td}>{c.active ? <Button size="sm" variant="danger" onClick={() => del.run(c.id)}>Revoke</Button> : <Badge tone="red">revoked</Badge>}</td></tr>)}</Table>
      )}</div>
    </Card>
  );
}

function Webhooks() {
  const q = useQuery<Webhook[]>(() => api.integ.webhooks(), []);
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>([EVENTS[0]]);
  const [open, setOpen] = useState<string | null>(null);
  const [created, setCreated] = useState<Webhook | null>(null);
  const create = useAction(async () => { const w = await api.integ.createWebhook({ url, events }); setCreated(w); q.setData((p) => [w, ...(p ?? [])]); setUrl(""); });
  const del = useAction(async (id: string) => { await api.integ.deleteWebhook(id); q.setData((p) => (p ?? []).filter((w) => w.id !== id)); });
  const test = useAction(async (id: string) => { await api.integ.testWebhook(id); setOpen(null); setTimeout(() => setOpen(id), 50); });
  const urlOk = !url || /^https:\/\//.test(url);
  return (
    <Card title="Webhooks">
      <form className="space-y-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void create.run(); }}>
        <TextField label="Endpoint URL (https)" value={url} onChange={(ev) => setUrl(ev.target.value)} error={urlOk ? undefined : "Must be https://"} required />
        <fieldset><legend className="text-sm font-medium">Events</legend>
          <div className="mt-1 flex flex-wrap gap-3">{EVENTS.map((s) => <label key={s} className="flex items-center gap-1 text-sm"><input type="checkbox" checked={events.includes(s)} onChange={(ev) => setEvents(ev.target.checked ? [...events, s] : events.filter((x) => x !== s))} /><code>{s}</code></label>)}</div>
        </fieldset>
        <Button type="submit" busy={create.busy} disabled={!url || !urlOk || !events.length}>Add webhook</Button>
      </form>
      <ErrorBox error={create.error ?? del.error ?? test.error} />
      {created?.secret && <div role="alert" className="mt-3 rounded border border-amber-300 bg-amber-50 p-2 text-sm">Signing secret (HMAC-SHA256) — {created.note ?? "copy it now"}: <code className="break-all">{created.secret}</code></div>}
      <div className="mt-4 space-y-2">{q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).map((w) => (
        <div key={w.id} className="rounded border border-slate-200 p-2 text-sm">
          <div className="flex flex-wrap items-center gap-2"><code className="flex-1 break-all">{w.url}</code>{w.events.map((e) => <Badge key={e}>{e}</Badge>)}
            <Button size="sm" variant="ghost" onClick={() => test.run(w.id)} busy={test.busy}>Send test</Button><Button size="sm" variant="ghost" onClick={() => setOpen(open === w.id ? null : w.id)}>Deliveries</Button><Button size="sm" variant="danger" onClick={() => del.run(w.id)}>Delete</Button></div>
          {open === w.id && <Deliveries id={w.id} />}
        </div>
      ))}</div>
    </Card>
  );
}

function Deliveries({ id }: { id: string }) {
  const q = useQuery<WebhookDelivery[]>(() => api.integ.webhookDeliveries(id), [id]);
  const redeliver = useAction(async (did: string) => { await api.integ.redeliver(did); await q.reload(); });
  if (q.loading) return <Loading />;
  if (q.error) return <ErrorBox error={q.error} />;
  if (!q.data?.length) return <p className="mt-2 text-xs text-slate-600">No deliveries yet.</p>;
  return (
    <div className="mt-2">
      <Table head={["Event", "Status", "Attempts", "HTTP", "Error", "When", ""]}>{q.data.map((d) => <tr key={d.id}><td className={`${td} font-mono text-xs`}>{d.event_type}</td><td className={td}><StatusChip status={d.status} /></td><td className={`${td} num`}>{d.attempts}</td><td className={`${td} num`}>{d.last_status_code ?? "—"}</td><td className={`${td} text-xs`}>{d.last_error ?? "—"}</td><td className={td}>{fmtDateTime(d.delivered_at ?? d.created_at)}</td><td className={td}>{d.status === "failed" && <Button size="sm" variant="ghost" onClick={() => redeliver.run(d.id)} busy={redeliver.busy}>Redeliver</Button>}</td></tr>)}</Table>
      <ErrorBox error={redeliver.error} />
    </div>
  );
}
