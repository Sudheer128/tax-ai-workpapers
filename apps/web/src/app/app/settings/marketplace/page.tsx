"use client";
import type { MarketplaceTemplate } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Button, Card, Empty, ErrorBox, Loading, StatusChip } from "@/components/ui";

/** Template marketplace (F-063): DSL-only templates, versioned, reviewed before publishing. */
export default function Marketplace() {
  const { can } = useSession();
  const q = useQuery<MarketplaceTemplate[]>(() => api.workpapers.marketplace(), []);
  const review = useAction(async (id: string, decision: "approve" | "reject") => { const t = await api.workpapers.reviewMarketplace(id, decision); q.setData((p) => (p ?? []).map((x) => (x.id === id ? { ...x, ...t } : x))); });
  return (
    <Card title="Template marketplace (F-063)">
      <p className="mb-3 text-sm text-slate-700">Specialist workpaper templates. They are declarative (no executable code), versioned, and reviewed before they can be used. Approved templates appear in every engagement’s workpaper list.</p>
      <ErrorBox error={review.error} />
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).length === 0 ? <Empty title="No marketplace templates yet">Build one in the template builder and submit it for review.</Empty> : (
        <ul className="grid gap-3 md:grid-cols-2">
          {q.data!.map((t) => (
            <li key={t.id} className="rounded-lg border border-slate-200 p-3">
              <div className="flex items-center justify-between gap-2"><p className="font-semibold">{t.name}</p><StatusChip status={t.status} /></div>
              <p className="text-xs text-slate-600"><span className="font-mono">{t.code}</span> · v{t.version} · {t.visibility}{t.validation && (t.validation.ok ? " · validation passed" : " · validation failed")}</p>
              {t.review_notes && <p className="mt-1 text-xs text-slate-700">Review notes: {t.review_notes}</p>}
              {t.description && <p className="mt-1 text-sm">{t.description}</p>}
              {can("admin") && t.status === "submitted" && (
                <div className="mt-2 flex gap-2"><Button size="sm" variant="success" onClick={() => review.run(t.id, "approve")} busy={review.busy}>Approve & publish</Button><Button size="sm" variant="danger" onClick={() => review.run(t.id, "reject")} busy={review.busy}>Reject</Button></div>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
