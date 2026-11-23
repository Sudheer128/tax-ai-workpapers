/**
 * Evidence viewer (F-011). Opened by tapping any number: params refType+refId resolve via
 * GET /evidence/{ref_type}/{ref_id}. Citations without a field id open by documentId+pageNo.
 */
import React from "react";
import { Stack, useLocalSearchParams, useRouter } from "expo-router";
import { isStaff, useAuth } from "../../src/auth/AuthContext";
import { Button, Card, ErrorBox, Loading, P, Screen } from "../../src/components/ui";
import { EvidenceImage } from "../../src/components/EvidenceImage";
import { useQuery, useSensitiveScreen } from "../../src/lib/hooks";
import type { Evidence, EvidenceRefType } from "../../src/api/types";

export default function EvidenceScreen() {
  useSensitiveScreen("evidence");
  const p = useLocalSearchParams<{ refType?: string; refId?: string; documentId?: string; pageNo?: string; snippet?: string }>();
  const { api, me } = useAuth();
  const router = useRouter();

  const q = useQuery<Evidence>(async () => {
    if (p.refType && p.refId) return api.evidence.get(p.refType as EvidenceRefType, p.refId);
    if (p.documentId) {
      const pageNo = Number(p.pageNo || "1");
      const [doc, pages] = await Promise.all([api.documents.get(p.documentId), api.documents.pages(p.documentId).catch(() => [])]);
      const pg = pages.find((x) => x.page_no === pageNo);
      return {
        document_id: doc.id,
        document_name: doc.generated_name || doc.original_filename,
        page_no: pageNo,
        bbox: null,
        snippet: p.snippet ?? null,
        page_width: pg?.width ?? 0,
        page_height: pg?.height ?? 0,
        image_url: api.documents.pageImagePath(doc.id, pageNo),
      };
    }
    throw new Error("No evidence reference given.");
  }, [p.refType, p.refId, p.documentId, p.pageNo], { refetchOnFocus: false });

  const ev = q.data;
  return (
    <Screen>
      <Stack.Screen options={{ title: ev ? `Page ${ev.page_no}` : "Evidence" }} />
      <ErrorBox message={q.error} onRetry={q.reload} />
      {!ev && q.loading ? <Loading /> : null}
      {ev ? (
        <>
          <Card>
            <P>{ev.document_name}</P>
            <P muted>
              Page {ev.page_no}
              {ev.bbox ? ` · region ${ev.bbox.map((n) => Math.round(n)).join(", ")}` : " · no region recorded"}
            </P>
            {ev.snippet ? <P style={{ fontStyle: "italic", marginTop: 6 }}>“{ev.snippet}”</P> : null}
          </Card>
          <EvidenceImage
            imageUrl={ev.image_url || api.documents.pageImagePath(ev.document_id, ev.page_no)}
            pageWidth={ev.page_width}
            pageHeight={ev.page_height}
            bbox={ev.bbox}
          />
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
                    pageNo: String(ev.page_no),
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
