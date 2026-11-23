"use client";
import type { ChecklistItem, Document, Engagement, PortalRequest } from "@taxai/shared-ts";
import { ApiError, api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Uploader } from "@/components/uploader";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, StatusChip, fmtDate } from "@/components/ui";

/** Client portal (F-006): a client sees only the requests addressed to them and their own documents. */
export default function Portal() {
  const { me } = useSession();
  const requests = useQuery<PortalRequest[]>(() => api.platform.portalRequests(), []);
  const engagements = useQuery<Engagement[]>(() => api.engagements.list(), []);
  return (
    <div className="space-y-5">
      <PageHeader title={`Welcome, ${me.user.name.split(" ")[0]}`} subtitle={`${me.firm.name} has asked for the documents below. Uploads are encrypted and only visible to your accountant.`} />
      {requests.loading ? <Loading /> : requests.error ? <ErrorBox error={requests.error} /> : (requests.data ?? []).length === 0 ? <Empty title="No open requests">Your accountant hasn’t requested anything yet.</Empty> :
        requests.data!.map((r) => <RequestCard key={r.id} r={r} engagement={engagements.data?.find((e) => e.id === r.engagement_id)} />)}
    </div>
  );
}

function RequestCard({ r, engagement }: { r: PortalRequest; engagement?: Engagement }) {
  const checklist = useQuery<ChecklistItem[]>(() => api.platform.checklist(r.engagement_id), [r.engagement_id]);
  const docs = useQuery<Document[]>(() => api.documents.list(r.engagement_id), [r.engagement_id]);
  const items = r.items ?? (checklist.data ?? []).filter((i) => r.checklist_item_ids.includes(i.id) && i.visible_to_client !== false);
  const mine = (docs.data ?? []).filter((d) => d.source === "portal");

  async function upload(file: File, onProgress: (f: number) => void): Promise<Document | undefined> {
    onProgress(0.3);
    const out = await api.platform.portalUpload(r.id, [{ file, name: file.name }]);
    const res = out.results[0];
    if (!res?.ok) throw new ApiError(422, res?.error ?? "File rejected");
    onProgress(1);
    void checklist.reload(); void docs.reload();
    return res.document;
  }

  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{r.title} {r.status && <StatusChip status={r.status} />}</span>}
      actions={<span className="text-xs text-slate-600">{r.engagement_name ?? engagement?.name}{engagement && ` · FY ${engagement.financial_year}`}{r.created_at && ` · requested ${fmtDate(r.created_at)}`}</span>}>
      <div className="grid gap-5 lg:grid-cols-2">
        <div>
          <h3 className="mb-2 text-sm font-semibold">What we need</h3>
          {checklist.loading && !r.items ? <Loading /> : items.length === 0 ? <p className="text-sm text-slate-600">See the note from your accountant.</p> : (
            <ul className="space-y-1">{items.map((i) => (
              <li key={i.id} className="flex items-center justify-between rounded border border-slate-200 px-3 py-2 text-sm">
                <span>{i.label}{!i.required && <span className="text-xs text-slate-600"> (if applicable)</span>}</span>
                <StatusChip status={i.status} label={i.status === "missing" ? "needed" : i.status} />
              </li>
            ))}</ul>
          )}
          {mine.length > 0 && (
            <>
              <h3 className="mb-1 mt-4 text-sm font-semibold">You’ve uploaded</h3>
              <ul className="space-y-1 text-sm">{mine.map((d) => <li key={d.id} className="flex items-center justify-between"><span className="truncate">{d.original_filename}</span><Badge tone={d.status === "rejected" || d.status === "failed" ? "red" : "green"}>{d.status === "rejected" || d.status === "failed" ? "couldn’t read — please re-upload" : "received"}</Badge></li>)}</ul>
            </>
          )}
        </div>
        <div>
          <h3 className="mb-2 text-sm font-semibold">Upload</h3>
          <Uploader engagementId={r.engagement_id} source="portal" compact uploadFn={upload} />
        </div>
      </div>
    </Card>
  );
}
