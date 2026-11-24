"use client";
import { useState, type FormEvent } from "react";
import { SOURCE_KINDS, type ImportMapping, type SourceKind, type ZohoStatus } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, Empty, ErrorBox, Input, Loading, SelectField, Table, TextField, td } from "@/components/ui";

/** Canonical fields accepted by mapping `columns` (taxai.integrations.imports.ALL_FIELDS). */
const CANONICAL = ["txn_date", "description", "amount", "debit", "credit", "direction", "balance", "reference", "counterparty", "account_code", "tax_id", "section", "tax"];

/** Firm-level integrations (F-008, F-044–F-047). Engagement-level actions live on each engagement's Import / export tab. */
export default function IntegrationSettings() {
  const { can } = useSession();
  const sp = typeof window !== "undefined" ? new URLSearchParams(window.location.search) : null;
  const zohoResult = sp?.get("zoho");
  const zoho = useQuery<ZohoStatus>(() => api.integ.zohoStatus(), []);
  const connect = useAction(async () => window.location.assign((await api.integ.zohoConnect()).authorize_url));
  const disconnect = useAction(async () => { await api.integ.zohoDisconnect(); await zoho.reload(); });
  return (
    <>
      <Card title="Connections">
        <ul className="divide-y divide-slate-100 text-sm">
          <li className="flex flex-wrap items-center justify-between gap-2 py-2"><span><strong>Tally</strong> <Badge tone="amber">beta</Badge><span className="block text-slate-600">XML/CSV import and export. Validate against your Tally version before relying on it.</span></span></li>
          <li className="flex flex-wrap items-center justify-between gap-2 py-2"><span><strong>Zoho Books</strong> <Badge tone="amber">beta</Badge><span className="block text-slate-600">OAuth, read-only scopes, reconciled sync logs.</span></span>{zoho.data?.connected ? <span className="flex items-center gap-2"><Badge tone="green">connected</Badge>{can("admin") && <Button size="sm" variant="ghost" onClick={() => disconnect.run()} busy={disconnect.busy}>Disconnect</Button>}</span>
            : can("admin") && <Button size="sm" variant="secondary" onClick={() => connect.run()} busy={connect.busy}>Connect</Button>}
            {zohoResult && <span className="w-full text-xs">{zohoResult === "connected" ? "Zoho Books connected." : zohoResult === "denied" ? "Zoho access was denied." : "Zoho connection failed."}</span>}
            <span className="w-full"><ErrorBox error={zoho.error ?? connect.error ?? disconnect.error} /></span></li>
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
  const [mode, setMode] = useState("debit_credit");
  const [headerRow, setHeaderRow] = useState("1");
  const create = useAction(async () => {
    const columns = Object.fromEntries(Object.entries(cols).filter(([, v]) => v.trim()));
    const m = await api.integ.createImportMapping({ name, config: { source_kind: kind, columns, amount_mode: mode, header_row: Number(headerRow) || 1 } });
    q.setData((p) => [...(p ?? []), m]); setName("");
  });
  return (
    <Card title="Excel / CSV import mappings (F-044)">
      <form className="space-y-3" onSubmit={(ev: FormEvent) => { ev.preventDefault(); void create.run(); }}>
        <div className="grid gap-3 sm:grid-cols-2">
          <TextField label="Mapping name" value={name} onChange={(ev) => setName(ev.target.value)} required placeholder="e.g. HDFC statement CSV" />
          <SelectField label="Imports as" value={kind} onChange={(ev) => setKind(ev.target.value as SourceKind)}>{SOURCE_KINDS.map((k) => <option key={k}>{k}</option>)}</SelectField>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <SelectField label="Amounts are" value={mode} onChange={(ev) => setMode(ev.target.value)}><option value="debit_credit">Separate debit and credit columns</option><option value="signed">One signed amount column</option><option value="type_column">Amount + Dr/Cr type column</option></SelectField>
          <TextField label="Header row" type="number" min={1} value={headerRow} onChange={(ev) => setHeaderRow(ev.target.value)} />
        </div>
        <p className="text-sm text-slate-700">Map our fields to the column headings in your file (or a column letter like <code>$C</code>). Leave blank to skip.</p>
        <div className="grid gap-2 sm:grid-cols-3">
          {CANONICAL.map((c) => <label key={c} className="text-sm"><code>{c}</code><Input className="mt-1 py-1" value={cols[c] ?? ""} onChange={(ev) => setCols({ ...cols, [c]: ev.target.value })} /></label>)}
        </div>
        <Button type="submit" busy={create.busy} disabled={!name}>Save mapping</Button>
      </form>
      <ErrorBox error={create.error} />
      <div className="mt-4">{q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).length === 0 ? <Empty title="No mappings" /> : (
        <Table head={["Name", "Source", "Amounts", "Columns"]}>{q.data!.map((m) => <tr key={m.id}><td className={td}>{m.name}{m.builtin && <Badge className="ml-1">built-in</Badge>}</td><td className={td}>{m.config.source_kind}</td><td className={td}>{m.config.amount_mode?.replace(/_/g, " ")}</td><td className={`${td} text-xs`}>{Object.entries(m.config.columns).map(([k, v]) => `${k} ← ${Array.isArray(v) ? v.join(" / ") : v}`).join(" · ")}</td></tr>)}</Table>
      )}</div>
    </Card>
  );
}
