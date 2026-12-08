"use client";
/**
 * Evidence viewer (F-011, U-01): clicking any document-derived figure opens the source page image with the
 * bounding box highlighted, the snippet, the parser version and the discussion thread for that item.
 */
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { formatINR, type BBox, type Evidence, type EvidenceRefType, type SourcePreview } from "@taxai/shared-ts";
import { api, saveDownload } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { Badge, Button, ErrorBox, Loading, Modal, cx } from "./ui";
import { CommentThread } from "./comments";

export type EvidenceTarget =
  | { refType: EvidenceRefType; refId: string; label?: string; engagementId?: string }
  | { documentId: string; pageNo: number | null; bbox?: BBox | null; snippet?: string | null; documentName?: string; label?: string; engagementId?: string };

const Ctx = createContext<{ open: (t: EvidenceTarget) => void }>({ open: () => {} });
export const useEvidence = () => useContext(Ctx);

export function EvidenceProvider({ children }: { children: ReactNode }) {
  const [target, setTarget] = useState<EvidenceTarget | null>(null);
  const open = useCallback((t: EvidenceTarget) => setTarget(t), []);
  return (
    <Ctx.Provider value={{ open }}>
      {children}
      <Modal open={!!target} onClose={() => setTarget(null)} title={target?.label ? `Evidence — ${target.label}` : "Evidence"} wide>
        {target && <EvidenceView target={target} />}
      </Modal>
    </Ctx.Provider>
  );
}

/** What the viewer needs; a full `Evidence` (GET /evidence/...) or a direct page reference (citations, hints). */
export type EvidenceViewData = Pick<Evidence, "document_id" | "document_name" | "page_no" | "bbox" | "snippet" | "page_width" | "page_height" | "image_url">
  & Partial<Pick<Evidence, "available" | "parser_version" | "original_filename" | "preview_url">>;

/** Location prefix the parsers write into snippets: "[row 5 col 2]", "[Sheet!A15]", "[line 9]", "[$.data.x[3]]". */
export function snippetRef(snippet: string | null | undefined): string | null {
  if (!snippet?.startsWith("[")) return null;
  let depth = 0;
  for (let i = 0; i < snippet.length; i++) {
    if (snippet[i] === "[") depth++;
    else if (snippet[i] === "]" && --depth === 0) return snippet.slice(1, i);
  }
  return null;
}

function previewUrlFor(documentId: string, snippet: string | null | undefined): string {
  const ref = snippetRef(snippet);
  return `/v1/documents/${encodeURIComponent(documentId)}/source-preview${ref ? `?ref=${encodeURIComponent(ref)}` : ""}`;
}

function EvidenceView({ target }: { target: EvidenceTarget }) {
  const isRef = "refType" in target;
  const ev = useQuery<EvidenceViewData>(async () => {
    if ("refType" in target) return api.review.evidence(target.refType, target.refId);
    return { document_id: target.documentId, document_name: target.documentName ?? "Source document", page_no: target.pageNo, bbox: target.bbox ?? null,
      snippet: target.snippet ?? null, page_width: null, page_height: null,
      image_url: target.pageNo ? `/v1/documents/${encodeURIComponent(target.documentId)}/pages/${target.pageNo}/image` : null,
      preview_url: target.pageNo ? null : previewUrlFor(target.documentId, target.snippet) };
  }, [JSON.stringify(target)]);

  if (ev.loading) return <Loading label="Opening source…" />;
  if (ev.error) return <ErrorBox error={ev.error} title="Could not load evidence" />;
  const e = ev.data!;
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_320px]">
      <PageWithBox evidence={e} />
      <aside className="space-y-3 text-sm">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-600">Source file</p>
          <p className="break-all font-medium text-slate-900" data-testid="evidence-document">{e.document_name}</p>
          {e.original_filename && e.original_filename !== e.document_name && <p className="break-all text-xs text-slate-600">Uploaded as {e.original_filename}</p>}
          <p className="text-slate-700">{e.page_no ? <>Page {e.page_no}</> : "Row / line reference"}{e.bbox && <> · region [{e.bbox.map((n) => Math.round(n)).join(", ")}] pt</>}</p>
          {e.parser_version && <p className="text-xs text-slate-600">Parser {e.parser_version}</p>}
        </div>
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-600">Snippet</p>
          {e.snippet ? <blockquote className="mt-1 rounded border-l-4 border-amber-400 bg-amber-50 px-2 py-1 font-mono text-xs text-slate-900">{e.snippet}</blockquote> : <p className="text-slate-600">No snippet recorded.</p>}
        </div>
        {!e.bbox && e.image_url && <p className="rounded bg-slate-100 p-2 text-xs text-slate-700">No bounding box recorded for this value, so the whole page is shown. Values without provenance are never guessed.</p>}
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" size="sm" onClick={async () => saveDownload(await api.documents.file(e.document_id), e.document_name)}>Download source file</Button>
          {target.engagementId && <Link className="text-xs font-medium text-brand underline" href={`/app/engagements/${target.engagementId}/documents?doc=${e.document_id}`}>Open in documents</Link>}
        </div>
        {isRef && target.engagementId && (
          <div className="border-t border-slate-200 pt-3">
            <CommentThread engagementId={target.engagementId} refType={target.refType} refId={target.refId} documentId={e.document_id} pageNo={e.page_no} compact />
          </div>
        )}
      </aside>
    </div>
  );
}

/** Page image (fetched with the session so it works for cookie and demo bearer auth) with the box overlay. */
export function PageWithBox({ evidence }: { evidence: EvidenceViewData }) {
  if (!evidence.image_url && evidence.preview_url) return <SourcePreviewView url={evidence.preview_url} />;
  return <PageImage evidence={evidence} />;
}

function PageImage({ evidence }: { evidence: EvidenceViewData }) {
  const [src, setSrc] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [dims, setDims] = useState<{ w: number; h: number } | null>(
    evidence.page_width && evidence.page_height ? { w: evidence.page_width, h: evidence.page_height } : null);

  useEffect(() => {
    let url: string | null = null;
    let cancelled = false;
    setSrc(null); setErr(null);
    const imageUrl = evidence.available === false ? null : evidence.image_url;
    if (!imageUrl) { setErr("No page image for this source (CSV, XLSX, JSON or text rows). The snippet shows the exact source row."); return; }
    api.raw("GET", imageUrl, { headers: { Accept: "image/*" } })
      .then((r) => r.blob())
      .then((b) => { if (!cancelled) { url = URL.createObjectURL(b); setSrc(url); } })
      .catch(() => { if (!cancelled) setErr("No page image available for this source (non-PDF files show the snippet only)."); });
    if (!dims && evidence.page_no) {
      api.documents.pages(evidence.document_id).then((ps) => {
        const p = ps.find((x) => x.page_no === evidence.page_no);
        if (p && !cancelled) setDims({ w: p.width, h: p.height });
      }).catch(() => {});
    }
    return () => { cancelled = true; if (url) URL.revokeObjectURL(url); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [evidence.document_id, evidence.page_no, evidence.image_url]);

  if (err) return <div className="flex min-h-48 items-center justify-center rounded border border-slate-200 bg-slate-50 p-6 text-sm text-slate-700">{err}</div>;
  if (!src) return <Loading label="Rendering page…" />;
  const b = evidence.bbox;
  return (
    <div className="relative overflow-auto rounded border border-slate-300 bg-slate-100">
      <div className="relative inline-block">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={src} alt={`Page ${evidence.page_no} of ${evidence.document_name}`} className="block max-w-full" data-testid="evidence-page-image" />
        {b && dims && (
          <div aria-label="Highlighted source region" role="img" data-testid="evidence-highlight"
            className="pointer-events-none absolute rounded-sm border-2 border-red-600 bg-yellow-300/30 shadow-[0_0_0_9999px_rgba(15,23,42,0.18)]"
            style={{ left: `${(b[0] / dims.w) * 100}%`, top: `${(b[1] / dims.h) * 100}%`, width: `${((b[2] - b[0]) / dims.w) * 100}%`, height: `${((b[3] - b[1]) / dims.h) * 100}%` }} />
        )}
      </div>
    </div>
  );
}

/** CSV / XLSX / JSON / text source: the rows or lines around the evidence location, the exact one highlighted. */
function SourcePreviewView({ url }: { url: string }) {
  const p = useQuery<SourcePreview>(() => api.review.sourcePreview(url), [url]);
  if (p.loading) return <Loading label="Opening source rows…" />;
  if (p.error) return <ErrorBox error={p.error} title="Could not open the source file" />;
  const d = p.data!;
  const mark = "bg-yellow-200/80 outline outline-2 outline-red-600";
  if (d.kind === "table") return (
    <div className="space-y-1" data-testid="evidence-source-preview">
      <p className="text-xs text-slate-600">{d.sheet ? <>Sheet <strong>{d.sheet}</strong> · </> : null}{d.highlight_row ? <>Row {d.highlight_row}{d.highlight_col ? `, column ${d.highlight_col}` : ""} of {d.total_rows}</> : <>First rows of {d.total_rows} (no exact row recorded for this value)</>}</p>
      <div className="max-h-[60vh] overflow-auto rounded border border-slate-300">
        <table className="w-full border-collapse font-mono text-xs">
          <tbody>
            {d.rows.map((r) => (
              <tr key={r.n} className={cx(r.highlight ? "bg-yellow-100" : "odd:bg-white even:bg-slate-50", r.gap_after && "border-b-4 border-double border-slate-300")} data-highlight={r.highlight || undefined}>
                <th scope="row" className="sticky left-0 border-r border-slate-200 bg-slate-100 px-2 py-1 text-right font-normal text-slate-500">{r.n}</th>
                {r.cells.map((c, i) => <td key={i} className={cx("whitespace-nowrap border-r border-slate-100 px-2 py-1", r.highlight && d.highlight_col === i + 1 && mark)}>{c}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
  if (d.kind === "text") return (
    <div className="space-y-1" data-testid="evidence-source-preview">
      <p className="text-xs text-slate-600">{d.highlight_line ? <>Line {d.highlight_line} of {d.total_lines}</> : <>First lines of {d.total_lines} (no exact line recorded for this value)</>}</p>
      <pre className="max-h-[60vh] overflow-auto rounded border border-slate-300 bg-white p-0 font-mono text-xs">
        {d.lines.map((l) => <div key={l.n} className={cx("flex gap-3 px-2", l.highlight && mark)} data-highlight={l.highlight || undefined}><span className="w-10 shrink-0 select-none text-right text-slate-400">{l.n}</span><span className="whitespace-pre">{l.text}</span></div>)}
      </pre>
    </div>
  );
  return (
    <div className="space-y-1" data-testid="evidence-source-preview">
      <p className="text-xs text-slate-600">{d.highlight ? <>JSON node <code>{d.breadcrumbs.join(" › ")}</code></> : <>Whole file (no exact node recorded for this value)</>}</p>
      <pre className={cx("max-h-[60vh] overflow-auto rounded border border-slate-300 p-2 font-mono text-xs", d.highlight ? "bg-yellow-50" : "bg-white")}>{d.text}{d.truncated ? "\n…" : ""}</pre>
    </div>
  );
}

/**
 * A money figure that opens its evidence. Pass `ev` for document-derived values, or `href` for computed
 * values (totals) so the click opens the rows they are computed from.
 */
export function Amount({ paise, ev, href, className, signed }: { paise: number | null | undefined; ev?: EvidenceTarget | null; href?: string; className?: string; signed?: boolean }) {
  const { open } = useEvidence();
  const text = formatINR(paise, signed ? { plusSign: true } : undefined);
  const cls = cx("num font-medium underline decoration-dotted decoration-slate-400 underline-offset-2 hover:decoration-brand hover:text-brand", className);
  if (paise === null || paise === undefined) return <span className="num text-slate-500" title="No value extracted (unknown values are left empty, never guessed)">—</span>;
  if (ev) return <button type="button" className={cls} onClick={() => open(ev)} title="Open source evidence">{text}</button>;
  if (href) return <Link href={href} className={cls} title="Open the rows behind this total">{text}</Link>;
  return <span className="num font-medium" title="Computed value">{text}</span>;
}

/** Generic "view source" link for any non-money value (dates, ids, text). */
export function EvidenceLink({ ev, children, className }: { ev: EvidenceTarget; children: ReactNode; className?: string }) {
  const { open } = useEvidence();
  return <button type="button" onClick={() => open(ev)} className={cx("text-left underline decoration-dotted decoration-slate-400 underline-offset-2 hover:text-brand", className)} title="Open source evidence">{children}</button>;
}

export function Confidence({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) return <span className="text-slate-500">—</span>;
  const pct = Math.round(value * 100);
  return <Badge tone={pct >= 95 ? "green" : pct >= 80 ? "amber" : "red"} title="Extraction confidence">{pct}%</Badge>;
}
