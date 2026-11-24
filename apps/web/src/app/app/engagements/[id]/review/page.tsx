"use client";
import { useEffect, useState } from "react";
import { formatINR, parseINR, type Evidence, type FieldAction, type ReviewQueueItem } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { track } from "@/lib/analytics";
import { Amount, Confidence, PageWithBox } from "@/components/evidence";
import { CommentThread } from "@/components/comments";
import { Badge, Button, Card, Empty, ErrorBox, Input, Loading, TextField, cx, fmtDate, humanize } from "@/components/ui";

export default function ReviewQueue() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const q = useQuery<ReviewQueueItem[]>(() => api.review.queue(e.id), [e.id]);
  const items = [...(q.data ?? [])].sort((a, b) => Number(b.critical) - Number(a.critical) || a.confidence - b.confidence);
  const [sel, setSel] = useState<string | null>(null);
  const current = items.find((i) => i.id === sel) ?? items[0];

  return (
    <div className="space-y-4">
      <div className="rounded-md border border-blue-200 bg-blue-50 px-3 py-2 text-sm text-blue-950">
        Low-confidence and ambiguous values wait here for a person. <strong>Critical values are never auto-approved</strong>, and workpaper export stays blocked until they are resolved.
      </div>
      {q.loading && !q.data ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : items.length === 0 ? <Empty title="Review queue is empty">Every extracted value is confirmed or above the confidence threshold.</Empty> : (
        <div className="grid gap-4 lg:grid-cols-[minmax(320px,1fr)_2fr]">
          <Card title={`Needs review (${items.length})`}>
            <ul className="-m-2 max-h-[70vh] space-y-1 overflow-y-auto p-2" aria-label="Fields needing review">
              {items.map((f) => (
                <li key={f.id}>
                  <button onClick={() => setSel(f.id)} aria-current={current?.id === f.id}
                    className={cx("w-full rounded-md border px-3 py-2 text-left text-sm", current?.id === f.id ? "border-brand bg-blue-50" : "border-slate-200 bg-white hover:bg-slate-50")}>
                    <span className="flex items-center gap-2">
                      {f.critical && <Badge tone="red">critical</Badge>}
                      <span className="flex-1 font-medium">{humanize(f.field_key)}</span>
                      <Confidence value={f.confidence} />
                    </span>
                    <span className="mt-0.5 block text-xs text-slate-600">{display(f)} · {f.document.generated_name ?? f.document.original_filename} {f.page_no ? `p.${f.page_no}` : ""}</span>
                  </button>
                </li>
              ))}
            </ul>
          </Card>
          {current && <ReviewPanel key={current.id} f={current} canAct={can("write")} engagementId={e.id} onDone={() => { q.setData((p) => (p ?? []).filter((x) => x.id !== current.id)); setSel(null); }} />}
        </div>
      )}
    </div>
  );
}

function display(f: ReviewQueueItem) {
  if (f.data_type === "money") return formatINR(f.value_paise);
  if (f.data_type === "date") return fmtDate(f.value_date);
  return f.value_text ?? "—";
}

function ReviewPanel({ f, canAct, engagementId, onDone }: { f: ReviewQueueItem; canAct: boolean; engagementId: string; onDone: () => void }) {
  const ev = useQuery<Evidence>(() => api.review.evidence("field", f.id), [f.id]);
  const [mode, setMode] = useState<FieldAction | null>(null);
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);

  useEffect(() => {
    setValue(f.data_type === "money" ? (f.value_paise === null ? "" : formatINR(f.value_paise, { symbol: false })) : f.data_type === "date" ? f.value_date ?? "" : f.value_text ?? "");
  }, [f]);

  async function act(action: FieldAction) {
    setBusy(true); setErr(null);
    try {
      const body: Parameters<typeof api.review.updateField>[1] = { action, reason: reason || undefined };
      if (action === "correct") {
        if (f.data_type === "money") body.value_paise = parseINR(value);
        else if (f.data_type === "date") body.value_date = value || null;
        else body.value_text = value;
      }
      await api.review.updateField(f.id, body);
      track("field_reviewed", { result: action });
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  let moneyErr: string | undefined;
  if (mode === "correct" && f.data_type === "money" && value) { try { parseINR(value); } catch { moneyErr = "Enter an amount like 1,23,456.78"; } }

  return (
    <Card title={<span className="flex items-center gap-2">{humanize(f.field_key)} {f.critical && <Badge tone="red">critical</Badge>}</span>}
      actions={<span className="text-xs text-slate-600">{f.extractor} · parser {f.parser_version}</span>}>
      <div className="grid gap-4 xl:grid-cols-[3fr_2fr]">
        <div>{ev.loading ? <Loading label="Loading source page…" /> : ev.error ? <ErrorBox error={ev.error} /> : ev.data && <PageWithBox evidence={ev.data} />}</div>
        <div className="space-y-3 text-sm">
          <div>
            <p className="text-xs uppercase tracking-wide text-slate-600">Extracted value</p>
            <p className="text-lg">{f.data_type === "money" ? <Amount paise={f.value_paise} ev={{ refType: "field", refId: f.id, label: f.field_key, engagementId }} /> : display(f)}</p>
            <p className="text-slate-700">Confidence <Confidence value={f.confidence} /> · {f.document.generated_name ?? f.document.original_filename}{f.page_no ? `, page ${f.page_no}` : ""}</p>
            {f.review_reason && <p className="mt-1 rounded bg-amber-50 px-2 py-1 text-xs text-amber-950">Why it is here: {f.review_reason}</p>}
            {f.snippet && <blockquote className="mt-1 rounded border-l-4 border-amber-400 bg-amber-50 px-2 py-1 font-mono text-xs">{f.snippet}</blockquote>}
          </div>
          {canAct ? (
            <div className="space-y-2 border-t border-slate-200 pt-3">
              <div className="flex flex-wrap gap-2">
                <Button variant="success" onClick={() => act("confirm")} busy={busy && mode === null}>Confirm as shown</Button>
                <Button variant="secondary" onClick={() => setMode(mode === "correct" ? null : "correct")} aria-expanded={mode === "correct"}>Correct…</Button>
                <Button variant="secondary" onClick={() => setMode(mode === "reject" ? null : "reject")} aria-expanded={mode === "reject"}>Reject…</Button>
              </div>
              {mode === "correct" && (
                <div className="space-y-2 rounded border border-slate-200 p-2">
                  {f.data_type === "date"
                    ? <TextField label="Correct date" type="date" value={value} onChange={(ev) => setValue(ev.target.value)} />
                    : <TextField label={f.data_type === "money" ? "Correct amount (₹)" : "Correct value"} value={value} onChange={(ev) => setValue(ev.target.value)} inputMode={f.data_type === "money" ? "decimal" : undefined} error={moneyErr} />}
                  <TextField label="Reason (recorded in the audit trail)" value={reason} onChange={(ev) => setReason(ev.target.value)} required />
                  <Button onClick={() => act("correct")} busy={busy} disabled={!reason || !!moneyErr}>Save correction</Button>
                </div>
              )}
              {mode === "reject" && (
                <div className="space-y-2 rounded border border-slate-200 p-2">
                  <label className="text-sm font-medium" htmlFor="rej">Why is this value wrong or unusable?</label>
                  <Input id="rej" value={reason} onChange={(ev) => setReason(ev.target.value)} />
                  <Button variant="danger" onClick={() => act("reject")} busy={busy} disabled={!reason}>Reject value</Button>
                </div>
              )}
              <ErrorBox error={err} />
            </div>
          ) : <p className="text-slate-600">Your role can view but not change review items.</p>}
          <div className="border-t border-slate-200 pt-3"><CommentThread engagementId={engagementId} refType="field" refId={f.id} documentId={f.document.id} pageNo={f.page_no} compact /></div>
        </div>
      </div>
    </Card>
  );
}
