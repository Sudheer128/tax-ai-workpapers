"use client";
import { useState, type FormEvent } from "react";
import { SOURCE_KINDS, type ImportMapping, type SourceKind } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, Empty, ErrorBox, Input, Loading, SelectField, Table, TextField, td } from "@/components/ui";

const CANONICAL = ["txn_date", "description", "amount", "debit", "credit", "balance", "reference", "counterparty", "account_code", "tax_id", "section"];

/** Firm-level integrations (F-008, F-044–F-047). Engagement-level actions live on each engagement's Import / export tab. */
export default function IntegrationSettings() {
  const { can } = useSession();
  return (
    <>
      <Card title="Connections">
        <ul className="divide-y divide-slate-100 text-sm">
          <li className="flex flex-wrap items-center justify-between gap-2 py-2"><span><strong>Tally</strong> <Badge tone="amber">beta</Badge><span className="block text-slate-600">XML/CSV import and export. Validate against your Tally version before relying on it.</span></span></li>
          <li className="flex flex-wrap items-center justify-between gap-2 py-2"><span><strong>Zoho Books</strong> <Badge tone="amber">beta</Badge><span className="block text-slate-600">OAuth, read-only scopes, reconciled sync logs.</span></span>{can("admin") && <a className="rounded-md border border-slate-300 px-3 py-1.5 font-medium" href={api.integ.zohoConnectUrl()}>Connect</a>}</li>
          <li className="py-2"><strong>Email forwarding inbox</strong><span className="block text-slate-600">Every engagement has a private forwarding address (see its Import / export tab). Attachments arrive as documents; duplicates and wrong-client files are flagged, never silently assigned.</span></li>
          <li className="py-2"><strong>Google Drive & Outlook</strong> <Badge tone="amber">beta</Badge><span className="block text-slate-600">Import with explicit per-source consent. Gmail API follows Google verification.</span></li>
        </ul>
      </Card>
      {can("write") && <MappingBuilder />}
    </>
  );
}

function MappingBuilder() {
  const q = useQuery<ImportMapping[]>(() => api.integ.importMappings(), []);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<SourceKind>("ledger");
  const [cols, setCols] = useState<Record<string, string>>({ txn_date: "Date", description: "Narration", debit: "Debit", credit: "Credit" });
  const create = useAction(async () => { const m = await api.integ.createImportMapping({ name, source_kind: kind, columns: Object.fromEntries(Object.entries(cols).filter(([, v]) => v)) }); q.setData((p) => [m, ...(p ?? [])]); setName(""); });
  return (
    <Card title="Excel / CSV import mappings (F-044)">
      <form className="space-y-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void create.run(); }}>
        <div className="grid gap-3 sm:grid-cols-2">
          <TextField label="Mapping name" value={name} onChange={(ev) => setName(ev.target.value)} required placeholder="e.g. HDFC statement CSV" />
          <SelectField label="Imports as" value={kind} onChange={(ev) => setKind(ev.target.value as SourceKind)}>{SOURCE_KINDS.map((k) => <option key={k}>{k}</option>)}</SelectField>
        </div>
        <p className="text-sm text-slate-700">Map our fields to the column headings in your file. Leave blank to skip.</p>
        <div className="grid gap-2 sm:grid-cols-3">
          {CANONICAL.map((c) => <label key={c} className="text-sm"><code>{c}</code><Input className="mt-1 py-1" value={cols[c] ?? ""} onChange={(ev) => setCols({ ...cols, [c]: ev.target.value })} /></label>)}
        </div>
        <Button type="submit" busy={create.busy} disabled={!name}>Save mapping</Button>
      </form>
      <ErrorBox error={create.error} />
      <div className="mt-4">{q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).length === 0 ? <Empty title="No mappings" /> : (
        <Table head={["Name", "Source", "Columns"]}>{q.data!.map((m) => <tr key={m.id}><td className={td}>{m.name}</td><td className={td}>{m.source_kind ?? "—"}</td><td className={`${td} text-xs`}>{Object.entries(m.columns ?? {}).map(([k, v]) => `${k} ← ${v}`).join(" · ")}</td></tr>)}</Table>
      )}</div>
    </Card>
  );
}
