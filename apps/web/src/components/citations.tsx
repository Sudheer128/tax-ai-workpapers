"use client";
import type { BBox } from "@taxai/shared-ts";
import { useEvidence } from "./evidence";

/** A citation from any AI output: Ask answers (field_id), exception explanations (txn_id, label "E1") or memo sources. */
export interface CitationItem {
  document_id: string; page_no: number | null; snippet: string | null; bbox?: BBox | null;
  document_name?: string; label?: string; field_id?: string | null; txn_id?: string | null;
}

/** Clickable citations: each opens the cited source (field or transaction evidence when known, else the cited page). */
export function Citations({ items, engagementId }: { items: CitationItem[]; engagementId?: string }) {
  const { open } = useEvidence();
  if (!items?.length) return null;
  return (
    <ol className="mt-2 space-y-1 text-xs" aria-label="Citations">
      {items.map((c, i) => {
        const label = c.label ?? `${i + 1}`;
        return (
          <li key={i} className="flex gap-2">
            <span className="font-semibold text-slate-600">[{label}]</span>
            <button className="text-left underline decoration-dotted underline-offset-2 hover:text-brand"
              onClick={() => open(c.field_id ? { refType: "field", refId: c.field_id, label: `Citation ${label}`, engagementId }
                : c.txn_id ? { refType: "transaction", refId: c.txn_id, label: `Citation ${label}`, engagementId }
                : { documentId: c.document_id, pageNo: c.page_no, bbox: c.bbox ?? null, snippet: c.snippet, documentName: c.document_name, label: `Citation ${label}`, engagementId })}>
              {c.document_name ?? "Source"}{c.page_no ? `, p.${c.page_no}` : ""}{c.snippet ? <>: “{c.snippet}”</> : null}
            </button>
          </li>
        );
      })}
    </ol>
  );
}
