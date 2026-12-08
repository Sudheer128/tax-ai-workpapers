"use client";
/**
 * Multi-file / folder upload with per-file progress, errors and retry (F-003, F-005).
 * Each file is its own request, so one failure never affects the others. Files from RESUMABLE_MB up are sent in
 * chunks, and Retry continues from the bytes the server already has. Credits and limits are shown
 * before anything is sent (F-055).
 */
import { useCallback, useRef, useState, type DragEvent } from "react";
import type { BillingPlan, ClientDataConsent, Document, DocSource } from "@taxai/shared-ts";
import { ApiError, api, errorMessage } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { track } from "@/lib/analytics";
import { Badge, Button, Progress, cx, fmtBytes } from "./ui";

export const ALLOWED_EXT = ["pdf", "png", "jpg", "jpeg", "xlsx", "csv", "json", "txt", "xml"];
export const MAX_MB = 50;
const RESUMABLE_MB = 5;

type Item = { key: string; file: File; name: string; progress: number; state: "queued" | "uploading" | "done" | "error"; error?: string; doc?: Document; uploadId?: string };

function precheck(f: File): string | null {
  const ext = f.name.split(".").pop()?.toLowerCase() ?? "";
  if (!ALLOWED_EXT.includes(ext)) return `.${ext || "?"} files are not accepted (allowed: ${ALLOWED_EXT.join(", ")})`;
  if (f.size > MAX_MB * 1024 * 1024) return `Larger than ${MAX_MB} MB`;
  if (f.size === 0) return "Empty file";
  return null;
}

export function Uploader({ engagementId, source = "upload", onUploaded, entityId, compact, uploadFn }:
  { engagementId: string; source?: DocSource; onUploaded?: (d: Document) => void; entityId?: string | null; compact?: boolean;
    uploadFn?: (file: File, onProgress: (f: number) => void) => Promise<Document | undefined> }) {
  const [items, setItems] = useState<Item[]>([]);
  const [drag, setDrag] = useState(false);
  const [fatal, setFatal] = useState<unknown>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const dirRef = useRef<HTMLInputElement>(null);
  const plan = useQuery<BillingPlan>(() => api.platform.billingPlan(), [], !compact);
  // Trust gate: firm users confirm the client's authorisation once before uploading real documents.
  const gated = !uploadFn && (source === "upload" || source === "mobile");
  const consent = useQuery<ClientDataConsent>(async () => {
    const e = await api.engagements.get(engagementId);
    return api.clients.dataConsent(e.client_id);
  }, [engagementId], gated);
  const reloadConsent = consent.reload;
  const [agree, setAgree] = useState(false);
  const [saving, setSaving] = useState(false);
  const blocked = gated && (consent.loading || (!!consent.data?.required && !consent.data.accepted));
  async function confirmConsent() {
    if (!consent.data) return;
    setSaving(true);
    try {
      await api.clients.setDataConsent(consent.data.client_id, true, consent.data.statement_version);
      await consent.reload();
    } catch (e) { setFatal(e); } finally { setSaving(false); }
  }

  const patch = (key: string, p: Partial<Item>) => setItems((prev) => prev.map((i) => (i.key === key ? { ...i, ...p } : i)));

  const uploadItem = useCallback(async (it: Item) => {
    patch(it.key, { state: "uploading", progress: 0, error: undefined });
    try {
      let doc: Document | undefined;
      if (uploadFn) doc = await uploadFn(it.file, (f) => patch(it.key, { progress: f }));
      else if (it.file.size >= RESUMABLE_MB * 1024 * 1024) {
        const r = await api.documents.uploadResumable(engagementId, it.file, it.name, {
          source, entityId, resumeId: it.uploadId, onProgress: (f) => patch(it.key, { progress: f }),
          onSession: (uploadId) => { it.uploadId = uploadId; patch(it.key, { uploadId }); },
        });
        if (!r.ok) throw new Error(r.error ?? "Rejected by the server");
        doc = r.document;
      } else {
        const out = await api.documents.upload(engagementId, it.file, it.name, { source, entityId, onProgress: (f) => patch(it.key, { progress: f }) });
        const r = out.results[0];
        if (!r?.ok) throw new Error(r?.error ?? "Rejected by the server");
        doc = r.document;
      }
      patch(it.key, { state: "done", progress: 1, doc });
      if (doc) onUploaded?.(doc);
    } catch (e) {
      if (e instanceof ApiError && (e.status === 402 || e.status === 403 || e.status === 401)) setFatal(e);
      if (e instanceof ApiError && e.status === 428) void reloadConsent();
      patch(it.key, { state: "error", error: errorMessage(e) });
    }
  }, [engagementId, source, entityId, onUploaded, uploadFn, reloadConsent]);

  async function addFiles(list: FileList | File[]) {
    if (blocked) return;
    setFatal(null);
    const files = Array.from(list);
    const fresh: Item[] = files.map((f, i) => {
      const rel = (f as File & { webkitRelativePath?: string }).webkitRelativePath;
      const err = precheck(f);
      return { key: `${Date.now()}-${i}-${f.name}`, file: f, name: rel || f.name, progress: 0, state: err ? "error" : "queued", error: err ?? undefined };
    });
    setItems((p) => [...fresh, ...p]);
    track("upload_completed", { doc_count: files.length, source });
    // Small concurrency pool.
    const queue = fresh.filter((i) => i.state === "queued");
    const workers = Array.from({ length: Math.min(3, queue.length) }, async () => {
      while (queue.length) { const next = queue.shift()!; await uploadItem(next); }
    });
    await Promise.all(workers);
    void plan.reload();
  }

  function onDrop(e: DragEvent) {
    e.preventDefault(); setDrag(false);
    if (e.dataTransfer.files?.length) void addFiles(e.dataTransfer.files);
  }

  const remaining = plan.data?.remaining_credits;
  const rates = plan.data?.credit_rates;
  const outOfCredits = typeof remaining === "number" && remaining <= 0;
  const done = items.filter((i) => i.state === "done").length;
  const failed = items.filter((i) => i.state === "error").length;

  return (
    <div className="space-y-3">
      {!compact && plan.data && (
        <div className={cx("flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border px-3 py-2 text-sm", outOfCredits ? "border-red-300 bg-red-50 text-red-900" : "border-slate-200 bg-slate-50 text-slate-800")} role="status">
          <span><strong>Credits remaining:</strong> <span className="num">{remaining}</span> of <span className="num">{plan.data.allowance}</span> ({plan.data.plan.name})</span>
          {rates && <span>Cost: {Object.entries(rates).filter(([, v]) => v > 0).map(([k, v]) => `${v} credit${v === 1 ? "" : "s"} per ${k.replace(/_/g, " ").replace(/ processed$/, "")}`).join(" · ")}</span>}
          <span>Room for about <span className="num">{plan.data.files_you_can_upload}</span> more files</span>
          <span>Max {MAX_MB} MB per file</span>
          {outOfCredits && <a href="/app/settings/billing" className="font-medium underline">Top up before uploading</a>}
        </div>
      )}
      {gated && consent.data?.required && !consent.data.accepted && (
        <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950" role="region" aria-label="Client data consent">
          <p className="font-medium">Before uploading this client’s documents</p>
          <label className="mt-2 flex items-start gap-2">
            <input type="checkbox" className="mt-1" checked={agree} onChange={(e) => setAgree(e.target.checked)} />
            <span>{consent.data.statement}</span>
          </label>
          <Button className="mt-2" size="sm" disabled={!agree} busy={saving} onClick={() => void confirmConsent()}>Confirm and enable upload</Button>
          <p className="mt-1 text-xs text-amber-900">Recorded once per client, with your name and the time, in the audit log.</p>
        </div>
      )}
      <div aria-disabled={blocked} onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)} onDrop={onDrop}
        className={cx("rounded-lg border-2 border-dashed p-6 text-center transition", drag ? "border-brand bg-blue-50" : "border-slate-300 bg-white", blocked && "pointer-events-none opacity-50")}>
        <p className="text-sm font-medium text-slate-900">Drag files or a whole folder here</p>
        <p className="mt-1 text-xs text-slate-600">PDF, JPG, PNG, XLSX, CSV, JSON, XML · virus, type and size checked on the server</p>
        <div className="mt-3 flex flex-wrap justify-center gap-2">
          <Button variant="secondary" onClick={() => fileRef.current?.click()}>Choose files</Button>
          <Button variant="secondary" onClick={() => dirRef.current?.click()}>Choose folder</Button>
        </div>
        <input ref={fileRef} type="file" multiple className="sr-only" aria-label="Choose files to upload" accept={ALLOWED_EXT.map((e) => "." + e).join(",")}
          onChange={(e) => { if (e.target.files) void addFiles(e.target.files); e.target.value = ""; }} />
        <input ref={dirRef} type="file" multiple className="sr-only" aria-label="Choose a folder to upload"
          {...({ webkitdirectory: "", directory: "" } as Record<string, string>)}
          onChange={(e) => { if (e.target.files) void addFiles(e.target.files); e.target.value = ""; }} />
      </div>
      {fatal instanceof ApiError && fatal.status === 402 && <p role="alert" className="rounded border border-amber-300 bg-amber-50 p-2 text-sm text-amber-950">Upload refused: not enough credits. <a className="underline" href="/app/settings/billing">Top up</a>, then retry the failed files below. Files already uploaded are safe.</p>}
      {items.length > 0 && (
        <div className="rounded-md border border-slate-200 bg-white">
          <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2 text-xs text-slate-700" aria-live="polite">
            <span>{done} uploaded · {failed} failed · {items.length - done - failed} in progress</span>
            <button className="underline" onClick={() => setItems((p) => p.filter((i) => i.state !== "done"))}>Clear finished</button>
          </div>
          <ul className="max-h-72 divide-y divide-slate-100 overflow-y-auto">
            {items.map((i) => (
              <li key={i.key} className="px-3 py-2 text-sm">
                <div className="flex items-center gap-2">
                  <span className="flex-1 truncate" title={i.name}>{i.name}</span>
                  <span className="text-xs text-slate-600">{fmtBytes(i.file.size)}</span>
                  {i.state === "done" && <Badge tone={i.doc?.status === "duplicate" ? "violet" : "green"}>{i.doc?.status === "duplicate" ? "duplicate — resolve below" : "uploaded"}</Badge>}
                  {i.state === "error" && <Badge tone="red">failed</Badge>}
                  {i.state === "queued" && <Badge>queued</Badge>}
                  {i.state === "error" && !precheck(i.file) && <Button size="sm" variant="secondary" onClick={() => uploadItem(i)}>Retry</Button>}
                </div>
                {i.state === "uploading" && <div className="mt-1"><Progress value={i.progress} label={`Uploading ${i.name}`} /></div>}
                {i.error && <p className="mt-0.5 text-xs text-red-700">{i.error}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
