/**
 * Evidence viewer (F-011). Opened by tapping any number: params refType+refId resolve via
 * GET /evidence/{field|transaction}/{id} -> {document_id, document_name, page_no, bbox (PDF points),
 * snippet, page_width, page_height, image_url ("/v1/..." or null), available}. When `available` is
 * false (CSV/XLSX/TXT rows) there is no page image, so the snippet is shown instead.
 * Citations without a field/transaction id open by documentId+pageNo.
 */
import React from "react";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { isStaff, useAuth } from "../../src/auth/AuthContext";
import { Button, Card, ErrorBox, Loading, P, Screen } from "../../src/components/ui";
import { EvidenceImage } from "../../src/components/EvidenceImage";
import { useQuery, useSensitiveScreen } from "../../src/lib/hooks";
import { formatDate, formatPaise } from "../../src/lib/money";
import type { BBox, Evidence, EvidenceRefType } from "../../src/api/types";

/** What the viewer needs; built from GET /evidence or from a document page. */
interface EvidenceView {
  document_id: string;
  document_name: string;
  page_no: number | null;
  bbox: BBox | null;
  snippet: string | null;
  page_width: number | null;
  page_height: number | null;
  image_url: string | null;
  available: boolean;
  evidence?: Evidence;
}

function valueLine(ev: Evidence): string | null {
  if (ev.ref_type === "transaction" && ev.amount_paise !== undefined) {
    return `${formatPaise(ev.amount_paise)} ${ev.direction ?? ""} · ${formatDate(ev.txn_date)}`;
  }
  if (ev.ref_type === "field") {
    const v = ev.value_paise != null ? formatPaise(ev.value_paise) : ev.value_date ? formatDate(ev.value_date) : ev.value_text;
    return `${(ev.field_key ?? "").replace(/_/g, " ")}: ${v ?? "—"}`;
  }
  return null;
}

export default function EvidenceScreen() {
  useSensitiveScreen("evidence");
  const p = useLocalSearchParams<{ refType?: string; refId?: string; documentId?: string; pageNo?: string; snippet?: string }>();
  const { api, me } = useAuth();
  const router = useRouter();

  const q = useQuery<EvidenceView>(async () => {
    if (p.refType && p.refId) {
      const ev = await api.review.evidence(p.refType as EvidenceRefType, p.refId);
      return { ...ev, evidence: ev };
    }
    if (p.documentId) {
      const pageNo = Number(p.pageNo || "1");
      const [doc, pages] = await Promise.all([api.documents.get(p.documentId), api.documents.pages(p.documentId)]);
      const pg = pages.find((x) => x.page_no === pageNo);
      return {
        document_id: doc.id,
        document_name: doc.generated_name || doc.original_filename,
        page_no: pageNo,
        bbox: null,
        snippet: p.snippet ?? null,
        page_width: pg?.width ?? null,
        page_height: pg?.height ?? null,
        image_url: pg ? api.documents.pageImageUrl(doc.id, pageNo) : null,
        available: !!pg,
      };
    }
    throw new Error("No evidence reference given.");
  }, [p.refType, p.refId, p.documentId, p.pageNo], { refetchOnFocus: false });

  const ev = q.data;
  const line = ev?.evidence ? valueLine(ev.evidence) : null;
  return (
    <Screen>
      <Stack.Screen options={{ title: ev?.page_no ? `Page ${ev.page_no}` : "Evidence" }} />
      <ErrorBox message={q.error} onRetry={q.reload} />
      {!ev && q.loading ? <Loading /> : null}
      {ev ? (
        <>
          <Card>
            <P>{ev.document_name}</P>
            {line ? <P style={{ fontWeight: "600" }}>{line}</P> : null}
            <P muted>
              {ev.page_no ? `Page ${ev.page_no}` : "Row evidence"}
              {ev.available ? (ev.bbox ? " · highlighted region" : " · no region recorded") : ""}
            </P>
            {ev.snippet ? <P style={{ fontStyle: "italic", marginTop: 6 }}>“{ev.snippet}”</P> : null}
            {!ev.available ? (
              <P muted style={{ fontSize: 13, marginTop: 6 }}>
                This source has no page image (spreadsheet, CSV or text row); the line above is the exact source text.
              </P>
            ) : null}
          </Card>
          {ev.available && ev.image_url ? (
            <EvidenceImage imageUrl={ev.image_url} pageWidth={ev.page_width} pageHeight={ev.page_height} bbox={ev.bbox} />
          ) : null}
          {isStaff(me) ? (
            <Button
              title="Comment on this"
              kind="secondary"
              onPress={() =>
                router.push({
                  pathname: "/comments",
                  params: {
                    refType: p.refType ?? "document",
                    refId: p.refId ?? ev.document_id,
                    documentId: ev.document_id,
                    ...(ev.page_no ? { pageNo: String(ev.page_no) } : {}),
                  },
                })
              }
            />
          ) : null}
        </>
      ) : null}
    </Screen>
  );
}
