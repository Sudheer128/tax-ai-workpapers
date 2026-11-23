"use client";
import { use, useState, type FormEvent } from "react";
import type { Client, Engagement, Entity } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { EngagementTable } from "@/components/app-bits";
import { NewEngagementForm } from "@/components/forms";
import { Badge, Button, Card, Empty, ErrorBox, Loading, PageHeader, SelectField, Table, TextField, td, humanize } from "@/components/ui";

export default function ClientDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { can } = useSession();
  const clients = useQuery<Client[]>(() => api.clients.list(), []);
  const entities = useQuery<Entity[]>(() => api.clients.entities(id), [id]);
  const engagements = useQuery<Engagement[]>(() => api.engagements.list(id), [id]);
  const [newEng, setNewEng] = useState(false);
  const client = clients.data?.find((c) => c.id === id);

  if (clients.loading) return <Loading />;
  if (clients.error) return <ErrorBox error={clients.error} />;
  if (!client) return <ErrorBox error={new Error("Client not found")} />;

  return (
    <div className="space-y-5">
      <PageHeader title={client.name} subtitle={<>{humanize(client.client_type)}{client.pan && <> · PAN <span className="font-mono">{client.pan}</span></>}</>}
        actions={can("write") && <Button onClick={() => setNewEng(!newEng)}>{newEng ? "Close" : "New engagement"}</Button>} />
      {newEng && <Card title="New engagement"><NewEngagementForm clients={[client]} defaultClientId={id} engagements={engagements.data} /></Card>}
      <Card title="Engagements">
        {engagements.loading ? <Loading /> : engagements.error ? <ErrorBox error={engagements.error} /> : (engagements.data ?? []).length === 0 ? <Empty title="No engagements for this client" /> : <EngagementTable items={engagements.data!} clients={[client]} />}
      </Card>
      <Card title="Entities" actions={<span className="text-xs text-slate-600">Branches and subsidiaries are used for consolidation (F-030).</span>}>
        {entities.loading ? <Loading /> : entities.error ? <ErrorBox error={entities.error} /> : (
          <Table head={["Name", "Kind", "Parent", "PAN", "GSTIN", "TAN"]} caption="Entities">
            {(entities.data ?? []).map((e) => <tr key={e.id}><td className={td}>{e.name}</td><td className={td}><Badge>{e.kind}</Badge></td><td className={td}>{entities.data?.find((p) => p.id === e.parent_id)?.name ?? "—"}</td><td className={`${td} font-mono`}>{e.pan ?? "—"}</td><td className={`${td} font-mono`}>{e.gstin ?? "—"}</td><td className={`${td} font-mono`}>{e.tan ?? "—"}</td></tr>)}
          </Table>
        )}
        {can("write") && <NewEntityForm clientId={id} parents={entities.data ?? []} onCreated={entities.reload} />}
      </Card>
    </div>
  );
}

function NewEntityForm({ clientId, parents, onCreated }: { clientId: string; parents: Entity[]; onCreated: () => void }) {
  const [f, setF] = useState({ name: "", kind: "branch", parent_id: "", pan: "", gstin: "", tan: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const gstinBad = f.gstin.length > 0 && !/^[0-9]{2}[A-Z0-9]{13}$/.test(f.gstin);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      await api.clients.createEntity(clientId, { name: f.name, kind: f.kind, parent_id: f.parent_id || null, pan: f.pan || null, gstin: f.gstin || null, tan: f.tan || null });
      setF({ name: "", kind: "branch", parent_id: "", pan: "", gstin: "", tan: "" });
      onCreated();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: k === "name" ? e.target.value : e.target.value.toUpperCase() });
  return (
    <form onSubmit={submit} className="mt-4 grid gap-3 border-t border-slate-100 pt-4 sm:grid-cols-3 lg:grid-cols-7 lg:items-end">
      <div className="lg:col-span-2"><TextField label="Entity name" required value={f.name} onChange={set("name")} /></div>
      <SelectField label="Kind" value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value })}><option value="branch">Branch</option><option value="subsidiary">Subsidiary</option><option value="primary">Primary</option></SelectField>
      <SelectField label="Parent" value={f.parent_id} onChange={(e) => setF({ ...f, parent_id: e.target.value })}><option value="">None</option>{parents.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</SelectField>
      <TextField label="GSTIN" value={f.gstin} onChange={set("gstin")} maxLength={15} error={gstinBad ? "15 characters" : undefined} />
      <TextField label="TAN" value={f.tan} onChange={set("tan")} maxLength={10} />
      <Button type="submit" busy={busy} disabled={!f.name || gstinBad}>Add entity</Button>
      <div className="sm:col-span-3 lg:col-span-7"><ErrorBox error={err} /></div>
    </form>
  );
}
