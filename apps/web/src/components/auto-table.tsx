"use client";
/**
 * Renders rows whose columns are defined by the server (schedules, consolidation packs).
 * Money columns (`*_paise`) are formatted, and when a row carries `txn_id` / `transaction_id` / `field_id`
 * its figures open the evidence for that row.
 */
import { formatINR } from "@taxai/shared-ts";
import { Amount, type EvidenceTarget } from "./evidence";
import { Table, humanize, renderValue, td } from "./ui";

const HIDDEN = new Set(["id", "txn_id", "transaction_id", "field_id", "document_id", "page_no", "bbox"]);

export function rowEvidence(r: Record<string, unknown>, engagementId?: string): EvidenceTarget | null {
  const txn = (r.txn_id ?? r.transaction_id) as string | undefined;
  if (txn) return { refType: "transaction", refId: txn, engagementId };
  if (r.field_id) return { refType: "field", refId: r.field_id as string, engagementId };
  if (r.document_id) return { documentId: r.document_id as string, pageNo: (r.page_no as number) ?? 1, bbox: (r.bbox as [number, number, number, number]) ?? null, engagementId };
  return null;
}

export function AutoTable({ rows, columns, engagementId, caption }: { rows: Record<string, unknown>[]; columns?: string[]; engagementId?: string; caption?: string }) {
  if (!rows.length) return <p className="text-sm text-slate-600">No rows.</p>;
  const cols = columns?.length ? columns : Array.from(new Set(rows.flatMap((r) => Object.keys(r)))).filter((c) => !HIDDEN.has(c));
  return (
    <Table head={cols.map((c) => humanize(c.replace(/_paise$/, "")))} caption={caption}>
      {rows.map((r, i) => {
        const ev = rowEvidence(r, engagementId);
        return (
          <tr key={i}>
            {cols.map((c) => {
              const v = r[c];
              if (c.endsWith("_paise") && (typeof v === "number" || v === null)) return <td key={c} className={`${td} text-right`}>{ev ? <Amount paise={v as number | null} ev={ev} /> : <span className="num">{formatINR(v as number | null)}</span>}</td>;
              return <td key={c} className={td}>{renderValue(v)}</td>;
            })}
          </tr>
        );
      })}
    </Table>
  );
}

/** Generic renderer for an object result: scalars as a list, arrays of objects as tables. */
export function AutoResult({ data, engagementId }: { data: Record<string, unknown>; engagementId?: string }) {
  const scalars = Object.entries(data).filter(([, v]) => v === null || typeof v !== "object");
  const tables = Object.entries(data).filter(([, v]) => Array.isArray(v) && v.every((x) => x && typeof x === "object")) as [string, Record<string, unknown>[]][];
  const objects = Object.entries(data).filter(([, v]) => v && typeof v === "object" && !Array.isArray(v)) as [string, Record<string, unknown>][];
  return (
    <div className="space-y-4">
      {scalars.length > 0 && (
        <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
          {scalars.map(([k, v]) => <div key={k} className="flex justify-between border-b border-slate-100 py-1"><dt className="text-slate-600">{humanize(k.replace(/_paise$/, ""))}</dt><dd className="num font-medium">{k.endsWith("_paise") && typeof v === "number" ? formatINR(v) : renderValue(v)}</dd></div>)}
        </dl>
      )}
      {objects.map(([k, v]) => <div key={k}><h3 className="mb-1 text-sm font-semibold">{humanize(k)}</h3><AutoResult data={v} engagementId={engagementId} /></div>)}
      {tables.map(([k, v]) => <div key={k}><h3 className="mb-1 text-sm font-semibold">{humanize(k)}</h3><AutoTable rows={v} engagementId={engagementId} caption={humanize(k)} /></div>)}
    </div>
  );
}
