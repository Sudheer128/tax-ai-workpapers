"use client";
import { useState } from "react";
import Link from "next/link";
import { formatINR, type CloudImportOut, type Document, type ExportRun, type ImportMapping, type ImportRun, type InboundItem, type InboxAddress, type IntegrationConsent, type ItrExport, type TallyExportReport, type TallyImportOut, type ZohoStatus } from "@taxai/shared-ts";
import { api, saveDownload } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Badge, Button, Card, ErrorBox, Input, Loading, SelectField, StatusChip, Table, td, fmtDateTime, humanize } from "@/components/ui";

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

/** Import-run summaries are per importer (rows, totals reconciliation, warnings); show the counts and any errors. */
function RunSummary({ r }: { r: ImportRun }) {
  const counts = Object.entries(r.summary).filter(([, v]) => typeof v === "number") as [string, number][];
  const warnings = (r.summary.warnings as string[] | undefined) ?? [];
  return (
    <div className="mt-3 space-y-1 rounded border border-slate-200 bg-slate-50 p-2 text-sm" role="status">
      <p><StatusChip status={r.status} /> {humanize(r.kind)} · mapping {r.mapping_ref} v{r.mapping_version} · {fmtDateTime(r.created_at)}</p>
      <dl className="grid grid-cols-2 gap-x-4 text-xs sm:grid-cols-3">
        {counts.map(([k, v]) => <div key={k} className="flex justify-between gap-2"><dt className="text-slate-600">{humanize(k.replace(/_paise$/, ""))}</dt><dd className="num">{k.endsWith("_paise") ? formatINR(v) : v}</dd></div>)}
      </dl>
      {warnings.length > 0 && <ul className="list-disc pl-5 text-xs text-amber-900">{warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>}
      {r.errors.length > 0 && <ul className="list-disc pl-5 text-xs text-red-800">{r.errors.map((x, i) => <li key={i}>{typeof x === "string" ? x : JSON.stringify(x)}</li>)}</ul>}
    </div>
  );
}

function ExcelImport() {
  const { engagement: e } = useEngagement();
  const maps = useQuery<ImportMapping[]>(() => api.integ.importMappings(), []);
  const runs = useQuery<ImportRun[]>(() => api.integ.imports(e.id), [e.id]);
  const docs = useDocs();
  const [mapping, setMapping] = useState("");
  const [doc, setDoc] = useState("");
  const [res, setRes] = useState<ImportRun | null>(null);
  const run = useAction(async () => { setRes(await api.integ.runImport(e.id, mapping, doc)); await runs.reload(); });
  const sheets = (docs.data ?? []).filter((d) => /\.(csv|xlsx)$/i.test(d.original_filename));
  return (
    <Card title="Excel / CSV import (F-044)">
      <p className="mb-3 text-sm text-slate-700">Map columns once, reuse the mapping. Imports never overwrite existing rows; totals are reconciled against the source file.</p>
      {maps.loading ? <Loading /> : (
        <div className="grid gap-3 sm:grid-cols-2">
          <SelectField label="Mapping" value={mapping} onChange={(ev) => setMapping(ev.target.value)}><option value="">Choose…</option>{(maps.data ?? []).map((m) => <option key={m.id} value={m.id}>{m.name}{m.builtin ? " (built-in)" : ""} · {m.config.source_kind}</option>)}</SelectField>
          <SelectField label="Uploaded CSV / XLSX" value={doc} onChange={(ev) => setDoc(ev.target.value)}><option value="">Choose…</option>{sheets.map((d) => <option key={d.id} value={d.id}>{d.generated_name ?? d.original_filename}</option>)}</SelectField>
        </div>
      )}
      <div className="mt-3 flex gap-2"><Button onClick={() => run.run()} busy={run.busy} disabled={!mapping || !doc}>Import</Button><Link className="self-center text-sm text-brand underline" href="/app/settings/integrations">Manage mappings</Link></div>
      <ErrorBox error={maps.error ?? run.error} />
      {res && <RunSummary r={res} />}
      {(runs.data ?? []).length > 0 && <p className="mt-2 text-xs text-slate-600">{runs.data!.length} earlier import runs on this engagement.</p>}
    </Card>
  );
}

function Exports() {
  const { engagement: e } = useEngagement();
  const [itr, setItr] = useState<ItrExport | null>(null);
  const history = useQuery<ExportRun[]>(() => api.integ.exportRuns(e.id), [e.id]);
  const dl = useAction(async (what: "csv" | "xlsx" | "exc" | "tally" | "sw") => {
    if (what === "csv" || what === "xlsx") saveDownload(await api.integ.exportTransactions(e.id, what), `transactions.${what}`);
    else if (what === "exc") saveDownload(await api.integ.exportExceptions(e.id, "xlsx"), "exceptions.xlsx");
    else if (what === "tally") saveDownload(await api.integ.tallyExport(e.id), "tally-export.xml");
    else saveDownload(await api.integ.taxSoftware(e.id), `tax-software-${e.financial_year}.csv`);
    await history.reload();
  });
  const itrRun = useAction(async () => { setItr(await api.integ.itrJson(e.id)); await history.reload(); });
  function saveItr() {
    if (!itr) return;
    saveDownload({ blob: new Blob([JSON.stringify(itr.itr, null, 2)], { type: "application/json" }), filename: `itr1-${e.financial_year}-DRAFT.json`, contentType: "application/json" }, "itr.json");
  }
  return (
    <Card title="Exports (F-044, F-045, F-047)">
      <div className="space-y-3 text-sm">
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" onClick={() => dl.run("csv")} busy={dl.busy}>Transactions CSV</Button>
          <Button variant="secondary" onClick={() => dl.run("xlsx")} busy={dl.busy}>Transactions XLSX</Button>
          <Button variant="secondary" onClick={() => dl.run("exc")} busy={dl.busy}>Exceptions XLSX</Button>
          <Button variant="secondary" onClick={() => dl.run("tally")} busy={dl.busy}>Tally XML</Button>
        </div>
        <div className="rounded border border-slate-200 p-3">
          <p className="font-medium">Tax software export</p>
          <p className="text-xs text-slate-600">Versioned mapping; each export includes a reject report listing anything that couldn’t be mapped. This prepares data for your filing tool — it does not file.</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button onClick={() => itrRun.run()} busy={itrRun.busy}>Build ITR-1 JSON ({e.financial_year})</Button>
            <Button variant="secondary" onClick={() => dl.run("sw")} busy={dl.busy}>Tax-software CSV</Button>
          </div>
          {itr && (
            <div className="mt-3 space-y-2">
              <p><Badge tone="amber">DRAFT</Badge> {itr.mapping.code} v{itr.mapping.version} ({itr.mapping.form}) — {itr.mapping.status}</p>
              {Object.entries(itr.schedules).map(([k, rows]) => <p key={k} className="text-xs">{humanize(k)}: {rows.length} rows</p>)}
              {itr.reject_report.length > 0 && (
                <details><summary className="cursor-pointer text-xs font-medium text-amber-900">Reject report ({itr.reject_report.length} items not mapped)</summary>
                  <ul className="mt-1 list-disc pl-5 text-xs">{itr.reject_report.map((r, i) => <li key={i}>{r.field_key ? humanize(r.field_key) : "item"} in {r.document_name ?? "document"}: {r.reason}</li>)}</ul>
                </details>
              )}
              <p className="text-xs text-slate-600">{itr.disclaimer}</p>
              <Button size="sm" onClick={saveItr}>Download JSON</Button>
            </div>
          )}
        </div>
        <ErrorBox error={dl.error ?? itrRun.error} />
        {(history.data ?? []).length > 0 && (
          <details><summary className="cursor-pointer text-xs font-medium">Export history ({history.data!.length})</summary>
            <Table head={["When", "Kind", "Mapping", "Exported", "Rejected"]}>
              {history.data!.map((r) => <tr key={r.id}><td className={td}>{fmtDateTime(r.created_at)}</td><td className={td}>{humanize(r.kind)}</td><td className={`${td} font-mono text-xs`}>{r.mapping_code} v{r.mapping_version}</td><td className={`${td} num`}>{r.exported_count}</td><td className={`${td} num`}>{r.rejected_count}</td></tr>)}
            </Table>
          </details>
        )}
      </div>
    </Card>
  );
}

function Tally() {
  const { engagement: e } = useEngagement();
  const docs = useDocs();
  const [doc, setDoc] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<TallyImportOut | null>(null);
  const [report, setReport] = useState<TallyExportReport | null>(null);
  const run = useAction(async () => setRes(await api.integ.tallyImport(e.id, file ? { file, name: file.name } : { documentId: doc })));
  const check = useAction(async () => setReport(await api.integ.tallyExportReport(e.id)));
  const mx = res?.mapping_exceptions ?? report?.mapping_exceptions;
  return (
    <Card title={<span>Tally import / export <Badge tone="amber">beta</Badge></span>}>
      <p className="mb-2 text-sm text-slate-700">Import a TallyPrime XML export (vouchers and ledger masters). Unknown ledgers and uncoded transactions are listed, never silently dropped.</p>
      <div className="grid gap-2">
        <label className="text-sm">Upload a Tally XML file<input type="file" accept=".xml,text/xml" className="mt-1 block w-full text-sm" onChange={(ev) => setFile(ev.target.files?.[0] ?? null)} /></label>
        <SelectField label="…or use a file already uploaded" value={doc} onChange={(ev) => setDoc(ev.target.value)}><option value="">Choose…</option>{(docs.data ?? []).filter((d) => /\.xml$/i.test(d.original_filename)).map((d) => <option key={d.id} value={d.id}>{d.original_filename}</option>)}</SelectField>
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button onClick={() => run.run()} busy={run.busy} disabled={!doc && !file}>Import from Tally</Button>
        <Button variant="secondary" onClick={() => check.run()} busy={check.busy}>Check Tally export</Button>
      </div>
      <ErrorBox error={run.error ?? check.error} />
      {res && <RunSummary r={res} />}
      {report && <p className="mt-2 text-sm">{report.vouchers_exported} vouchers would be exported · {report.excluded_count} transactions excluded · {report.verified ? "re-import verified" : "NOT verified"}</p>}
      {mx && (mx.unknown_ledgers.length > 0 || mx.uncoded_transactions.length > 0) && (
        <div className="mt-2 rounded border border-amber-300 bg-amber-50 p-2 text-xs text-amber-950">
          <p className="font-semibold">Mapping exceptions</p>
          {mx.unknown_ledgers.map((l) => <p key={l.ledger}>Account {l.ledger}: not a known Tally ledger ({l.lines} lines, Dr {formatINR(l.dr_paise)} / Cr {formatINR(l.cr_paise)})</p>)}
          {mx.uncoded_transactions.length > 0 && <p>{mx.uncoded_transactions.length} transactions have no account code.</p>}
          <p className="mt-1">{mx.action}</p>
        </div>
      )}
    </Card>
  );
}

function Zoho() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const status = useQuery<ZohoStatus>(() => api.integ.zohoStatus(), []);
  const syncs = useQuery<ImportRun[]>(() => api.integ.zohoSyncs(e.id), [e.id]);
  const [res, setRes] = useState<ImportRun | null>(null);
  const sync = useAction(async () => { setRes(await api.integ.zohoSync(e.id)); await syncs.reload(); });
  const connect = useAction(async () => { const r = await api.integ.zohoConnect(); window.location.assign(r.authorize_url); });
  const connected = status.data?.connected;
  return (
    <Card title={<span>Zoho Books <Badge tone="amber">beta</Badge></span>}>
      <p className="mb-2 text-sm text-slate-700">Read-only, permission-scoped import. Each sync produces a reconciled sync log.</p>
      {status.loading ? <Loading /> : (
        <p className="mb-2 text-sm">{connected ? <>Connected{status.data?.organizations?.length ? ` · ${status.data.organizations.map((o) => o.name).join(", ")}` : ""}</> : "Not connected."}</p>
      )}
      <div className="flex flex-wrap gap-2">
        {!connected && can("admin") && <Button variant="secondary" onClick={() => connect.run()} busy={connect.busy}>Connect Zoho Books</Button>}
        <Button onClick={() => sync.run()} busy={sync.busy} disabled={!connected}>Sync now</Button>
      </div>
      <ErrorBox error={status.error ?? sync.error ?? connect.error} />
      {res && <RunSummary r={res} />}
      {(syncs.data ?? []).length > 0 && <p className="mt-2 text-xs text-slate-600">Last sync {fmtDateTime(syncs.data![0].created_at)} ({syncs.data!.length} total)</p>}
    </Card>
  );
}

function Inbox() {
  const { engagement: e } = useEngagement();
  const q = useQuery<InboxAddress>(() => api.integ.inboxAddress(e.id), [e.id]);
  const items = useQuery<InboundItem[]>(() => api.integ.inboundItems(e.id), [e.id]);
  const rotate = useAction(async () => q.setData(await api.integ.rotateInboxAddress(e.id)));
  return (
    <Card title="Email forwarding inbox (F-008)">
      <p className="mb-2 text-sm text-slate-700">Forward client emails with attachments to this engagement’s private address. Duplicates and files that look like a different client are held for you, never silently assigned.</p>
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : q.data && (
        <div className="flex flex-wrap items-center gap-2">
          <code className="break-all rounded bg-slate-100 px-2 py-1 text-sm">{q.data.address}</code>
          <Button size="sm" variant="secondary" onClick={() => navigator.clipboard?.writeText(q.data!.address)}>Copy</Button>
          <Button size="sm" variant="ghost" onClick={() => rotate.run()} busy={rotate.busy}>Rotate address</Button>
        </div>
      )}
      <ErrorBox error={rotate.error} />
      {(items.data ?? []).length > 0 && (
        <ul className="mt-3 space-y-1 text-sm">{items.data!.map((i) => <li key={i.id} className="flex items-center gap-2"><StatusChip status={i.status} /><span className="flex-1 truncate">{i.filename}</span><span className="text-xs text-slate-600">{humanize(i.source)}{i.reason ? ` · ${i.reason}` : ""}</span></li>)}</ul>
      )}
    </Card>
  );
}

function Cloud() {
  const { engagement: e } = useEngagement();
  const consents = useQuery<IntegrationConsent[]>(() => api.integ.consents(), []);
  const [driveIds, setDriveIds] = useState("");
  const [driveToken, setDriveToken] = useState("");
  const [mailId, setMailId] = useState("");
  const [mailToken, setMailToken] = useState("");
  const [res, setRes] = useState<CloudImportOut | null>(null);
  const has = (source: string) => (consents.data ?? []).some((c) => c.source === source && c.active);
  const grant = useAction(async (source: "drive" | "outlook") => {
    await api.integ.grantConsent({ source, scope: `Import client documents from ${source === "drive" ? "Google Drive" : "Outlook"} into this engagement`, engagement_id: e.id });
    await consents.reload();
  });
  const split = (s: string) => s.split(/[\s,]+/).filter(Boolean);
  const drive = useAction(async () => setRes(await api.integ.driveImport({ engagement_id: e.id, file_ids: split(driveIds), access_token: driveToken })));
  const outlook = useAction(async () => setRes(await api.integ.outlookImport({ engagement_id: e.id, message_id: mailId.trim(), access_token: mailToken })));
  return (
    <Card title={<span>Google Drive & Outlook <Badge tone="amber">beta</Badge></span>}>
      <p className="mb-2 text-sm text-slate-700">Imports run with a short-lived OAuth access token you obtain for the client’s account; it is used once and not stored. Each source needs your recorded consent first.</p>
      <div className="grid gap-4">
        <div className="space-y-2 rounded border border-slate-200 p-2">
          <p className="text-sm font-medium">Google Drive {has("drive") ? <Badge tone="green">consent recorded</Badge> : <Button size="sm" variant="secondary" onClick={() => grant.run("drive")} busy={grant.busy}>Record consent</Button>}</p>
          <label className="block text-sm">Drive file IDs<Input className="mt-1" value={driveIds} onChange={(ev) => setDriveIds(ev.target.value)} placeholder="One or more, separated by commas" /></label>
          <label className="block text-sm">Access token<Input className="mt-1" type="password" value={driveToken} onChange={(ev) => setDriveToken(ev.target.value)} /></label>
          <Button variant="secondary" onClick={() => drive.run()} busy={drive.busy} disabled={!has("drive") || !driveIds || driveToken.length < 10}>Import from Drive</Button>
        </div>
        <div className="space-y-2 rounded border border-slate-200 p-2">
          <p className="text-sm font-medium">Outlook {has("outlook") ? <Badge tone="green">consent recorded</Badge> : <Button size="sm" variant="secondary" onClick={() => grant.run("outlook")} busy={grant.busy}>Record consent</Button>}</p>
          <label className="block text-sm">Message ID<Input className="mt-1" value={mailId} onChange={(ev) => setMailId(ev.target.value)} /></label>
          <label className="block text-sm">Access token<Input className="mt-1" type="password" value={mailToken} onChange={(ev) => setMailToken(ev.target.value)} /></label>
          <Button variant="secondary" onClick={() => outlook.run()} busy={outlook.busy} disabled={!has("outlook") || !mailId || mailToken.length < 10}>Import attachments</Button>
        </div>
      </div>
      <ErrorBox error={consents.error ?? grant.error ?? drive.error ?? outlook.error} />
      {res && (
        <ul className="mt-3 space-y-1 text-sm" role="status">
          {res.results.map((r) => <li key={r.external_ref}>{r.ok ? <StatusChip status={r.item?.status ?? "done"} /> : <Badge tone="red">failed</Badge>} {r.item?.filename ?? r.external_ref}{r.error && <span className="text-xs text-red-800"> — {r.error}</span>}{r.item?.reason && <span className="text-xs text-slate-600"> — {r.item.reason}</span>}</li>)}
        </ul>
      )}
    </Card>
  );
}
