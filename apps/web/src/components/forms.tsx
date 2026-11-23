"use client";
import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { TAX_LAW_LABEL, taxLawFor, type Client, type Engagement } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { CLIENT_TYPES, ENGAGEMENT_TYPES, fyOptions } from "@/lib/options";
import { Button, ErrorBox, SelectField, TextField } from "./ui";
import { TaxLawBadge } from "./app-bits";

export function NewClientForm({ onCreated }: { onCreated: (c: Client) => void }) {
  const [name, setName] = useState("");
  const [pan, setPan] = useState("");
  const [type, setType] = useState("individual");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const panBad = pan.length > 0 && !/^[A-Z]{5}[0-9]{4}[A-Z]$/.test(pan);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try { onCreated(await api.clients.create({ name, pan: pan || null, client_type: type })); setName(""); setPan(""); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[2fr_1fr_1fr_auto] sm:items-end">
      <TextField label="Client name" required value={name} onChange={(e) => setName(e.target.value)} />
      <TextField label="PAN (optional)" value={pan} onChange={(e) => setPan(e.target.value.toUpperCase())} maxLength={10} placeholder="ABCDE1234F" error={panBad ? "PAN looks like ABCDE1234F" : undefined} />
      <SelectField label="Type" value={type} onChange={(e) => setType(e.target.value)}>{CLIENT_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</SelectField>
      <Button type="submit" busy={busy} disabled={!name || panBad}>Add client</Button>
      <div className="sm:col-span-4"><ErrorBox error={err} /></div>
    </form>
  );
}

export function NewEngagementForm({ clients, defaultClientId, engagements, onCreated }: { clients: Client[]; defaultClientId?: string; engagements?: Engagement[]; onCreated?: (e: Engagement) => void }) {
  const router = useRouter();
  const years = fyOptions(8);
  const [clientId, setClientId] = useState(defaultClientId ?? clients[0]?.id ?? "");
  const [fy, setFy] = useState(years[1]);
  const [type, setType] = useState("income_tax");
  const [name, setName] = useState("");
  const [prior, setPrior] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const law = taxLawFor(fy);
  const priors = (engagements ?? []).filter((e) => e.client_id === clientId);
  const clientName = clients.find((c) => c.id === clientId)?.name ?? "";

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const eng = await api.engagements.create({ client_id: clientId, financial_year: fy, engagement_type: type,
        name: name || `${clientName} — ${ENGAGEMENT_TYPES.find(([v]) => v === type)?.[1].split(" (")[0]} ${fy}`, prior_engagement_id: prior || null });
      onCreated?.(eng);
      router.push(`/app/engagements/${eng.id}`);
    } catch (e) { setErr(e); setBusy(false); }
  }
  return (
    <form onSubmit={submit} className="grid gap-3 md:grid-cols-2">
      <SelectField label="Client" value={clientId} onChange={(e) => setClientId(e.target.value)} required>
        {clients.length === 0 && <option value="">Create a client first</option>}
        {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
      </SelectField>
      <SelectField label="Engagement type" value={type} onChange={(e) => setType(e.target.value)}>{ENGAGEMENT_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</SelectField>
      <div>
        <SelectField label="Financial year / tax year" value={fy} onChange={(e) => setFy(e.target.value)}>{years.map((y) => <option key={y} value={y}>{y}</option>)}</SelectField>
        {law && <p className="mt-1 flex items-center gap-2 text-xs text-slate-700"><TaxLawBadge law={law} /> {TAX_LAW_LABEL[law]}</p>}
      </div>
      <TextField label="Name (optional)" value={name} onChange={(e) => setName(e.target.value)} placeholder={clientName ? `${clientName} — ${fy}` : ""} />
      {priors.length > 0 && (
        <SelectField label="Prior-year engagement (for roll-forward)" value={prior} onChange={(e) => setPrior(e.target.value)} hint="Carried-forward items arrive as stale drafts until verified (F-026).">
          <option value="">None</option>
          {priors.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.financial_year})</option>)}
        </SelectField>
      )}
      <div className="md:col-span-2"><ErrorBox error={err} /></div>
      <div className="md:col-span-2"><Button type="submit" busy={busy} disabled={!clientId}>Create engagement</Button></div>
    </form>
  );
}
