"use client";
import { useState } from "react";
import Link from "next/link";
import type { Document, ImportMapping, ImportResult, InboxAddress } from "@taxai/shared-ts";
import { api, saveDownload } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { AutoResult } from "@/components/auto-table";
import { Badge, Button, Card, ErrorBox, Input, Loading, Select, SelectField } from "@/components/ui";

export default function Integrations() {
  const { can } = useSession();
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      {can("write") && <ExcelImport />}
      <Exports />
      {can("write") && <Tally />}
      {can("write") && <Zoho />}
      {can("write") && <Inbox />}
      {can("write") && <Cloud />}
    </div>
  );
}

function useDocs() {
  const { engagement: e } = useEngagement();
  return useQuery<Document[]>(() => api.documents.list(e.id), [e.id]);
}

function ResultBox({ r }: { r: ImportResult | null }) {
  if (!r) return null;
  return <div className="mt-3 rounded border border-slate-200 bg-slate-50 p-2" role="status"><AutoResult data={r} /></div>;
}

function ExcelImport() {
  const { engagement: e } = useEngagement();
  const maps = useQuery<ImportMapping[]>(() => api.integ.importMappings(), []);
  const docs = useDocs();
  const [mapping, setMapping] = useState("");
  const [doc, setDoc] = useState("");
  const [res, setRes] = useState<ImportResult | null>(null);
  const run = useAction(async () => setRes(await api.integ.runImport(e.id, mapping, doc)));
  const sheets = (docs.data ?? []).filter((d) => /\.(csv|xlsx)$/i.test(d.original_filename));
  return (
    <Card title="Excel / CSV import (F-044)">
      <p className="mb-3 text-sm text-slate-700">Map columns once, reuse the mapping. Imports never overwrite existing rows; totals are reconciled against the source file.</p>
      {maps.loading ? <Loading /> : (
        <div className="grid gap-3 sm:grid-cols-2">
          <SelectField label="Mapping" value={mapping} onChange={(ev) => setMapping(ev.target.value)}><option value="">Choose…</option>{(maps.data ?? []).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</SelectField>
          <SelectField label="Uploaded CSV / XLSX" value={doc} onChange={(ev) => setDoc(ev.target.value)}><option value="">Choose…</option>{sheets.map((d) => <option key={d.id} value={d.id}>{d.generated_name ?? d.original_filename}</option>)}</SelectField>
        </div>
      )}
      <div className="mt-3 flex gap-2"><Button onClick={() => run.run()} busy={run.busy} disabled={!mapping || !doc}>Import</Button><Link className="self-center text-sm text-brand underline" href="/app/settings/integrations">Manage mappings</Link></div>
      <ErrorBox error={maps.error ?? run.error} />
      <ResultBox r={res} />
    </Card>
  );
}

function Exports() {
  const { engagement: e } = useEngagement();
  const [fmt, setFmt] = useState("itr_json");
  const dl = useAction(async (what: "csv" | "xlsx" | "tally" | "itr" | "sw") => {
    if (what === "csv" || what === "xlsx") saveDownload(await api.integ.exportTransactions(e.id, what), `transactions.${what}`);
    else if (what === "tally") saveDownload(await api.integ.tallyExport(e.id), "tally-export.xml");
    else if (what === "itr") saveDownload(await api.integ.itrJson(e.id), `itr-${e.financial_year}.json`);
    else saveDownload(await api.integ.taxSoftware(e.id, fmt), `export-${fmt}`);
  });
  return (
    <Card title="Exports (F-044, F-045, F-047)">
      <div className="space-y-3 text-sm">
        <div className="flex flex-wrap gap-2"><Button variant="secondary" onClick={() => dl.run("csv")} busy={dl.busy}>Transactions CSV</Button><Button variant="secondary" onClick={() => dl.run("xlsx")} busy={dl.busy}>Transactions XLSX</Button><Button variant="secondary" onClick={() => dl.run("tally")} busy={dl.busy}>Tally XML</Button></div>
        <div className="rounded border border-slate-200 p-3">
          <p className="font-medium">Tax software export</p>
          <p className="text-xs text-slate-600">Versioned mapping; each export includes a reject report listing anything that couldn’t be mapped. This prepares data for your filing tool — it does not file.</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button onClick={() => dl.run("itr")} busy={dl.busy}>ITR JSON ({e.financial_year})</Button>
            <label className="text-sm"><span className="sr-only">Format</span><Select value={fmt} onChange={(ev) => setFmt(ev.target.value)} className="w-44"><option value="itr_json">ITR JSON</option><option value="csv">Mapped CSV</option><option value="xlsx">Mapped Excel</option></Select></label>
            <Button variant="secondary" onClick={() => dl.run("sw")} busy={dl.busy}>Export</Button>
          </div>
        </div>
        <ErrorBox error={dl.error} />
      </div>
    </Card>
  );
}

function Tally() {
  const { engagement: e } = useEngagement();
  const docs = useDocs();
  const [doc, setDoc] = useState("");
  const [res, setRes] = useState<ImportResult | null>(null);
  const run = useAction(async () => setRes(await api.integ.tallyImport(e.id, { document_id: doc })));
  return (
    <Card title={<span>Tally import <Badge tone="amber">beta</Badge></span>}>
      <p className="mb-2 text-sm text-slate-700">Import a Tally XML/CSV export already uploaded to this engagement. Mapping exceptions are listed, never silently dropped.</p>
      <SelectField label="Tally export file" value={doc} onChange={(ev) => setDoc(ev.target.value)}><option value="">Choose…</option>{(docs.data ?? []).filter((d) => /\.(xml|csv)$/i.test(d.original_filename)).map((d) => <option key={d.id} value={d.id}>{d.original_filename}</option>)}</SelectField>
      <Button className="mt-2" onClick={() => run.run()} busy={run.busy} disabled={!doc}>Import from Tally</Button>
      <ErrorBox error={run.error} />
      <ResultBox r={res} />
    </Card>
  );
}

function Zoho() {
  const { engagement: e } = useEngagement();
  const [res, setRes] = useState<ImportResult | null>(null);
  const sync = useAction(async () => setRes(await api.integ.zohoSync(e.id)));
  return (
    <Card title={<span>Zoho Books <Badge tone="amber">beta</Badge></span>}>
      <p className="mb-2 text-sm text-slate-700">Read-only, permission-scoped import. Each sync produces a reconciled sync log.</p>
      <div className="flex flex-wrap gap-2"><a className="rounded-md border border-slate-300 px-3 py-2 text-sm font-medium" href={api.integ.zohoConnectUrl()}>Connect Zoho (firm admin)</a><Button onClick={() => sync.run()} busy={sync.busy}>Sync now</Button></div>
      <ErrorBox error={sync.error} />
      <ResultBox r={res} />
    </Card>
  );
}

function Inbox() {
  const { engagement: e } = useEngagement();
  const q = useQuery<InboxAddress>(() => api.integ.inboxAddress(e.id), [e.id]);
  return (
    <Card title="Email forwarding inbox (F-008)">
      <p className="mb-2 text-sm text-slate-700">Forward client emails with attachments to this engagement’s private address. Duplicates and files that look like a different client are flagged for you, never silently assigned.</p>
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : q.data && (
        <div className="flex flex-wrap items-center gap-2"><code className="break-all rounded bg-slate-100 px-2 py-1 text-sm">{q.data.address}</code><Button size="sm" variant="secondary" onClick={() => navigator.clipboard?.writeText(q.data!.address)}>Copy</Button></div>
      )}
    </Card>
  );
}

function Cloud() {
  const { engagement: e } = useEngagement();
  const [consent, setConsent] = useState(false);
  const [driveIds, setDriveIds] = useState("");
  const [mailIds, setMailIds] = useState("");
  const [res, setRes] = useState<ImportResult | null>(null);
  const split = (s: string) => s.split(/[\s,]+/).filter(Boolean);
  const drive = useAction(async () => setRes(await api.integ.driveImport({ engagement_id: e.id, file_ids: split(driveIds), consent: true })));
  const outlook = useAction(async () => setRes(await api.integ.outlookImport({ engagement_id: e.id, message_ids: split(mailIds), consent: true })));
  return (
    <Card title={<span>Google Drive & Outlook <Badge tone="amber">beta</Badge></span>}>
      <label className="flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={consent} onChange={(ev) => setConsent(ev.target.checked)} />I have the client’s explicit consent to import documents from these sources for this engagement.</label>
      <div className="mt-3 grid gap-3">
        <label className="text-sm">Drive file IDs or links<Input className="mt-1" value={driveIds} onChange={(ev) => setDriveIds(ev.target.value)} placeholder="Paste one or more, separated by commas" /></label>
        <Button variant="secondary" onClick={() => drive.run()} busy={drive.busy} disabled={!consent || !driveIds}>Import from Drive</Button>
        <label className="text-sm">Outlook message IDs<Input className="mt-1" value={mailIds} onChange={(ev) => setMailIds(ev.target.value)} /></label>
        <Button variant="secondary" onClick={() => outlook.run()} busy={outlook.busy} disabled={!consent || !mailIds}>Import from Outlook</Button>
      </div>
      <ErrorBox error={drive.error ?? outlook.error} />
      <ResultBox r={res} />
    </Card>
  );
}
