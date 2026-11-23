"use client";
import type { Citation } from "@taxai/shared-ts";
import { useEvidence } from "./evidence";

/** Clickable citations: each opens the cited page (and field box when a field id is given). */
export function Citations({ items, engagementId }: { items: Citation[]; engagementId?: string }) {
  const { open } = useEvidence();
  if (!items?.length) return null;
  return (
    <ol className="mt-2 space-y-1 text-xs">
      {items.map((c, i) => (
        <li key={i} className="flex gap-2">
          <span className="font-semibold text-slate-600">[{i + 1}]</span>
          <button className="text-left underline decoration-dotted underline-offset-2 hover:text-brand"
            onClick={() => open(c.field_id ? { refType: "field", refId: c.field_id, label: `Citation ${i + 1}`, engagementId }
              : { documentId: c.document_id, pageNo: c.page_no, bbox: c.bbox ?? null, snippet: c.snippet, documentName: c.document_name, label: `Citation ${i + 1}`, engagementId })}>
            {c.document_name ?? "Source"}{c.page_no ? `, p.${c.page_no}` : ""}: “{c.snippet}”
          </button>
        </li>
      ))}
    </ol>
  );
}
