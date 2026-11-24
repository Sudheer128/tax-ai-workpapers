"use client";
import type { Engagement, PortalDocument, PortalRequest } from "@taxai/shared-ts";
import { ApiError, api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useSession } from "@/lib/session";
import { Uploader } from "@/components/uploader";
import { Badge, Card, Empty, ErrorBox, Loading, PageHeader, StatusChip, fmtDate } from "@/components/ui";

/** Client portal (F-006): a client sees only the requests addressed to them and their own uploads. */
export default function Portal() {
  const { me } = useSession();
  const requests = useQuery<PortalRequest[]>(() => api.platform.portalRequests(), []);
  const engagements = useQuery<Engagement[]>(() => api.engagements.list(), []);
  const docs = useQuery<PortalDocument[]>(() => api.platform.portalDocuments(), []);
  return (
    <div className="space-y-5">
      <PageHeader title={`Welcome, ${me.user.name.split(" ")[0]}`} subtitle={`${me.firm.name} has asked for the documents below. Uploads are encrypted and only visible to your accountant.`} />
      {(engagements.data ?? []).length > 0 && (
        <Card title="Your engagements">
          <ul className="flex flex-wrap gap-2" data-testid="portal-engagements">{engagements.data!.map((e) => <li key={e.id}><Badge tone="blue">{e.name} · FY {e.financial_year}</Badge></li>)}</ul>
        </Card>
      )}
      {requests.loading ? <Loading /> : requests.error ? <ErrorBox error={requests.error} /> : (requests.data ?? []).length === 0 ? <Empty title="No open requests">Your accountant hasn’t requested anything yet.</Empty> :
        requests.data!.map((r) => <RequestCard key={r.id} r={r} engagement={engagements.data?.find((e) => e.id === r.engagement_id)}
          uploads={(docs.data ?? []).filter((d) => d.request_id === r.id)} onUploaded={() => { void docs.reload(); void requests.reload(); }} />)}
    </div>
  );
}

function RequestCard({ r, engagement, uploads, onUploaded }: { r: PortalRequest; engagement?: Engagement; uploads: PortalDocument[]; onUploaded: () => void }) {
  async function upload(file: File, onProgress: (f: number) => void) {
    const out = await api.platform.portalUpload(r.id, [{ file, name: file.name }], undefined, { onProgress });
    const res = out.results[0];
    if (!res?.ok) throw new ApiError(422, res?.error ?? "File rejected");
    onUploaded();
    return undefined;
  }
  const bad = (s: string) => s === "rejected" || s === "failed";
  return (
    <Card title={<span className="flex flex-wrap items-center gap-2">{r.title} <StatusChip status={r.status} /></span>}
      actions={<span className="text-xs text-slate-600">{engagement?.name}{engagement && ` · FY ${engagement.financial_year}`} · requested {fmtDate(r.created_at)}{r.due_date && ` · due ${fmtDate(r.due_date)}`}</span>}>
      {r.message && <p className="mb-3 whitespace-pre-wrap text-sm text-slate-800">{r.message}</p>}
      <div className="grid gap-5 lg:grid-cols-2">
        <div>
          <h3 className="mb-2 text-sm font-semibold">What we need</h3>
          {r.items.length === 0 ? <p className="text-sm text-slate-600">See the note from your accountant.</p> : (
            <ul className="space-y-1">{r.items.map((i) => (
              <li key={i.id} className="flex items-center justify-between rounded border border-slate-200 px-3 py-2 text-sm">
                <span>{i.label}{!i.required && <span className="text-xs text-slate-600"> (if applicable)</span>}</span>
                <StatusChip status={i.status} label={i.status === "missing" ? "needed" : i.status} />
              </li>
            ))}</ul>
          )}
          {uploads.length > 0 && (
            <>
              <h3 className="mb-1 mt-4 text-sm font-semibold">You’ve uploaded</h3>
              <ul className="space-y-1 text-sm">{uploads.map((d) => <li key={d.id} className="flex items-center justify-between"><span className="truncate">{d.original_filename}</span><Badge tone={bad(d.status) ? "red" : d.status === "duplicate" ? "violet" : "green"}>{bad(d.status) ? "couldn’t read — please re-upload" : d.status === "duplicate" ? "already received" : "received"}</Badge></li>)}</ul>
            </>
          )}
        </div>
        <div>
          <h3 className="mb-2 text-sm font-semibold">Upload</h3>
          {r.status === "closed" ? <p className="text-sm text-slate-600">This request is closed.</p> : <Uploader engagementId={r.engagement_id} source="portal" compact uploadFn={upload} />}
        </div>
      </div>
    </Card>
  );
}
