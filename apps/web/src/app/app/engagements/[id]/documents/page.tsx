"use client";
import { Fragment, Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { DOC_TYPES, type AnomalyReport, type DocPatch, type Document, type DuplicateAction, type ExtractedField } from "@taxai/shared-ts";
import { api, saveDownload } from "@/lib/api";
import { useAction, usePoll, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { DOC_TYPE_LABEL } from "@/lib/options";
import { Uploader } from "@/components/uploader";
import { Amount, Confidence, EvidenceLink } from "@/components/evidence";
import { CommentThread } from "@/components/comments";
import { Badge, Button, Card, Empty, ErrorBox, Input, Loading, Select, StatusChip, Table, td, fmtBytes, fmtDate, humanize } from "@/components/ui";

const BUSY = new Set(["uploaded", "processing"]);

function Documents() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const sp = useSearchParams();
  const [statusF, setStatusF] = useState(sp.get("status") ?? "");
  const [typeF, setTypeF] = useState(sp.get("type") ?? "");
  const [open, setOpen] = useState<string | null>(sp.get("doc"));
  const docs = useQuery<Document[]>(() => api.documents.list(e.id), [e.id]);
  const anyBusy = (docs.data ?? []).some((d) => BUSY.has(d.status));
  usePoll(() => void docs.reload(), 3000, anyBusy);

  const list = (docs.data ?? []).filter((d) => (!statusF || d.status === statusF) && (!typeF || d.doc_type === typeF));
  const replace = (d: Document) => docs.setData((p) => (p ?? []).map((x) => (x.id === d.id ? { ...x, ...d } : x)));
  const byId = (id: string | null) => docs.data?.find((d) => d.id === id);

  return (
    <div className="space-y-5">
      {can("write") && (
        <Card title="Upload">
          <Uploader engagementId={e.id} onUploaded={(d) => docs.setData((p) => [...(p ?? []).filter((x) => x.id !== d.id), d])} />
        </Card>
      )}
      <Card title={`Documents (${docs.data?.length ?? 0})`} actions={<>
        <label className="text-sm"><span className="sr-only">Filter by status</span><Select value={statusF} onChange={(ev) => setStatusF(ev.target.value)} className="w-40"><option value="">All statuses</option>{["uploaded", "processing", "ready", "needs_review", "duplicate", "failed", "rejected"].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}</Select></label>
        <label className="text-sm"><span className="sr-only">Filter by type</span><Select value={typeF} onChange={(ev) => setTypeF(ev.target.value)} className="w-44"><option value="">All types</option>{DOC_TYPES.map((t) => <option key={t} value={t}>{DOC_TYPE_LABEL[t]}</option>)}</Select></label>
      </>}>
        {docs.loading && !docs.data ? <Loading /> : docs.error ? <ErrorBox error={docs.error} /> : list.length === 0 ? <Empty title="No documents">Upload files above, or ask the client through the portal.</Empty> : (
          <Table head={["Document", "Type", "Status", "Pages", "Source", "Received", ""]} caption="Documents">
            {list.map((d) => (
              <Fragment key={d.id}>
                <DocRow d={d} canWrite={can("write")} onChange={replace} expanded={open === d.id} onToggle={() => setOpen(open === d.id ? null : d.id)} original={byId(d.duplicate_of) ?? byId(d.version_of)} />
                {open === d.id && <tr><td colSpan={7} className="bg-slate-50 px-3 py-3"><DocDetail d={d} /></td></tr>}
              </Fragment>
            ))}
          </Table>
        )}
      </Card>
    </div>
  );
}

function DocRow({ d, canWrite, onChange, expanded, onToggle, original }: { d: Document; canWrite: boolean; onChange: (d: Document) => void; expanded: boolean; onToggle: () => void; original?: Document }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(d.generated_name ?? d.original_filename);
  const save = useAction(async () => { onChange(await api.documents.update(d.id, { generated_name: name })); setEditing(false); });
  const setType = useAction(async (t: string) => onChange(await api.documents.update(d.id, { doc_type: (t || null) as DocPatch["doc_type"] })));
  const retry = useAction(async () => onChange(await api.documents.retry(d.id)));
  const dup = useAction(async (a: DuplicateAction) => onChange(await api.documents.resolveDuplicate(d.id, a)));
  const dl = useAction(async () => saveDownload(await api.documents.file(d.id), d.generated_name ?? d.original_filename));
  const err = save.error ?? setType.error ?? retry.error ?? dup.error ?? dl.error;
  return (
    <tr className="align-top">
      <td className={td}>
        {editing ? (
          <form className="flex gap-1" onSubmit={(ev) => { ev.preventDefault(); void save.run(); }}>
            <label className="sr-only" htmlFor={`n-${d.id}`}>Document name</label>
            <Input id={`n-${d.id}`} value={name} onChange={(ev) => setName(ev.target.value)} className="min-w-64" autoFocus />
            <Button size="sm" type="submit" busy={save.busy}>Save</Button><Button size="sm" variant="ghost" type="button" onClick={() => setEditing(false)}>Cancel</Button>
          </form>
        ) : (
          <div>
            <button className="text-left font-medium text-slate-900 hover:text-brand" onClick={onToggle} aria-expanded={expanded}>{d.generated_name ?? d.original_filename}</button>
            {canWrite && <button className="ml-2 text-xs text-brand underline" onClick={() => setEditing(true)}>Rename</button>}
            {d.generated_name && <p className="text-xs text-slate-600">Original: {d.original_filename}</p>}
            <p className="text-xs text-slate-600">{fmtBytes(d.size_bytes)}{d.language && ` · ${d.language}`}</p>
          </div>
        )}
        {d.quality_flags.length > 0 && <div className="mt-1 flex flex-wrap gap-1">{d.quality_flags.map((q) => <Badge key={q} tone="amber">{humanize(q)}</Badge>)}</div>}
        {d.error && <p className="mt-1 text-xs text-red-700">{d.error}</p>}
        {d.status === "duplicate" && (
          <div className="mt-2 rounded border border-violet-300 bg-violet-50 p-2 text-xs text-violet-950">
            <p>Exact duplicate of <strong>{original?.generated_name ?? original?.original_filename ?? "an earlier file"}</strong>. It is not processed or posted until you decide (F-013).</p>
            {canWrite && <div className="mt-1 flex flex-wrap gap-1">
              <Button size="sm" variant="secondary" onClick={() => dup.run("discard")} busy={dup.busy}>Discard duplicate</Button>
              <Button size="sm" variant="secondary" onClick={() => dup.run("supersede")} busy={dup.busy}>Replace older version</Button>
              <Button size="sm" variant="secondary" onClick={() => dup.run("keep_both")} busy={dup.busy}>Keep both</Button>
            </div>}
          </div>
        )}
        {d.version_of && <p className="mt-1 text-xs text-violet-800">Supersedes {original?.generated_name ?? original?.original_filename ?? "an earlier version"}</p>}
        <ErrorBox error={err} />
      </td>
      <td className={td}>
        {canWrite ? (
          <label><span className="sr-only">Document type</span>
            <Select value={d.doc_type && d.doc_type !== "unknown" ? d.doc_type : ""} onChange={(ev) => setType.run(ev.target.value)} className="w-40 py-1 text-xs">
              <option value="">Unknown</option>{DOC_TYPES.map((t) => <option key={t} value={t}>{DOC_TYPE_LABEL[t]}</option>)}
            </Select>
          </label>
        ) : DOC_TYPE_LABEL[d.doc_type ?? ""] ?? "Unknown"}
        {d.doc_type_confidence !== null && <div className="mt-1"><Confidence value={d.doc_type_confidence} /></div>}
      </td>
      <td className={td}><StatusChip status={d.status} /></td>
      <td className={`${td} num`}>{d.page_count ?? "—"}</td>
      <td className={td}>{humanize(d.source)}</td>
      <td className={td}>{fmtDate(d.created_at)}</td>
      <td className={`${td} whitespace-nowrap`}>
        <Button size="sm" variant="ghost" onClick={() => dl.run()} busy={dl.busy}>Download</Button>
        {canWrite && ["failed", "needs_review", "ready"].includes(d.status) && <Button size="sm" variant="ghost" onClick={() => retry.run()} busy={retry.busy}>Reprocess</Button>}
      </td>
    </tr>
  );
}

function DocDetail({ d }: { d: Document }) {
  const { engagement: e } = useEngagement();
  const fields = useQuery<ExtractedField[]>(() => api.documents.fields(d.id), [d.id, d.status]);
  const anomalies = useQuery<AnomalyReport>(() => api.documents.anomalies(d.id), [d.id, d.status]);
  const hints = anomalies.data?.hints ?? [];
  return (
    <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
      <div>
        <h3 className="mb-2 text-sm font-semibold">Extracted fields</h3>
        {fields.loading ? <Loading /> : fields.error ? <ErrorBox error={fields.error} /> : (fields.data ?? []).length === 0 ? <p className="text-sm text-slate-600">No fields extracted yet.</p> : (
          <Table head={["Field", "Value", "Confidence", "Status", "Source"]}>
            {fields.data!.map((f) => {
              const ev = { refType: "field" as const, refId: f.id, label: f.field_key, engagementId: e.id };
              return (
                <tr key={f.id}>
                  <td className={td}>{humanize(f.field_key)}{f.critical && <Badge tone="red" className="ml-1">critical</Badge>}{f.review_reason && <span className="block text-xs text-amber-800">{f.review_reason}</span>}</td>
                  <td className={td}>{f.data_type === "money" ? <Amount paise={f.value_paise} ev={ev} /> : <EvidenceLink ev={ev}>{f.data_type === "date" ? fmtDate(f.value_date) : f.value_text ?? "—"}</EvidenceLink>}</td>
                  <td className={td}><Confidence value={f.confidence} /></td>
                  <td className={td}><StatusChip status={f.status} /></td>
                  <td className={`${td} text-xs text-slate-600`}>{f.page_no ? `p.${f.page_no}` : "row"} · {f.extractor} {f.parser_version}{f.snippet && <span className="block max-w-64 truncate font-mono" title={f.snippet}>{f.snippet}</span>}</td>
                </tr>
              );
            })}
          </Table>
        )}
      </div>
      <div className="space-y-4">
        <div>
          <h3 className="mb-1 text-sm font-semibold">Anomaly hints <span className="font-normal text-slate-600">(informational only)</span></h3>
          {anomalies.loading ? <Loading /> : anomalies.error ? <ErrorBox error={anomalies.error} /> : hints.length === 0 ? <p className="text-sm text-slate-600">No inconsistencies detected.</p> : (
            <ul className="max-h-80 space-y-1 overflow-y-auto">
              {hints.map((a) => (
                <li key={a.id} className="rounded border border-amber-200 bg-amber-50 p-2 text-xs text-amber-950">
                  <span className="font-semibold">{humanize(a.code)}</span>{" "}
                  {a.page_no ? <EvidenceLink ev={{ documentId: d.id, pageNo: a.page_no, bbox: a.bbox, documentName: d.generated_name ?? d.original_filename, label: humanize(a.code), engagementId: e.id }}>{a.message}</EvidenceLink> : a.message}
                </li>
              ))}
              {anomalies.data && <li className="text-[11px] text-amber-800">{anomalies.data.disclaimer}</li>}
            </ul>
          )}
        </div>
        <CommentThread engagementId={e.id} refType="document" refId={d.id} documentId={d.id} compact />
      </div>
    </div>
  );
}

export default function Page() { return <Suspense><Documents /></Suspense>; }
