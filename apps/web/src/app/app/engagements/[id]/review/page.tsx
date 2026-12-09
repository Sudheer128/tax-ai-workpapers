"use client";
import { useEffect, useRef, useState } from "react";
import { formatINR, parseINR, type Evidence, type FieldAction, type ReviewQueueItem } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { track } from "@/lib/analytics";
import { Amount, PageWithBox } from "@/components/evidence";
import { CommentThread } from "@/components/comments";
import { Empty, ErrorBox, Input, Loading, Spinner, TextField, cx, fmtDate, humanize } from "@/components/ui";

const confTone = (c: number) => (c < 0.7 ? "text-red-700" : c < 0.85 ? "text-amber-700" : "text-emerald-700");
const label = (k: string) => { const s = humanize(k); return s.charAt(0).toUpperCase() + s.slice(1); };
const docName = (f: ReviewQueueItem) => f.document.generated_name ?? f.document.original_filename;

export default function ReviewQueue() {
  const { engagement: e } = useEngagement();
  const { can } = useSession();
  const q = useQuery<ReviewQueueItem[]>(() => api.review.queue(e.id), [e.id]);
  const items = [...(q.data ?? [])].sort((a, b) => Number(b.critical) - Number(a.critical) || a.confidence - b.confidence);
  const [sel, setSel] = useState<string | null>(null);
  const [done, setDone] = useState(0);
  const idx = Math.max(0, items.findIndex((i) => i.id === sel));
  const current = items[idx];
  const strip = useRef<HTMLDivElement>(null);

  // Keep the selected card in view in the queue strip.
  useEffect(() => { strip.current?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" }); }, [current?.id]);

  const total = items.length + done;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-3xl text-sm text-slate-600">
          Low-confidence and ambiguous values wait here for a person. <strong className="text-slate-900">Critical values are never auto-approved</strong>, and workpaper export stays blocked until they are resolved.
        </p>
        {total > 0 && (
          <div className="flex items-center gap-3 text-sm" aria-label="Session progress">
            <span className="font-display font-bold">{done}<span className="font-sans font-normal text-slate-600"> of {total} done this session</span></span>
            <span className="h-1.5 w-40 overflow-hidden rounded-full bg-slate-200"><span className="block h-full bg-emerald-600 transition-all" style={{ width: `${(done / total) * 100}%` }} /></span>
          </div>
        )}
      </div>

      {q.loading && !q.data ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : items.length === 0 ? (
        <Empty title={done ? "All done — the review queue is empty" : "Review queue is empty"}>Every extracted value is confirmed or above the confidence threshold.</Empty>
      ) : (
        <>
          <div ref={strip} className="-mx-1 flex gap-2.5 overflow-x-auto px-1 pb-1" role="list" aria-label={`Fields needing review (${items.length})`}>
            {items.map((f) => {
              const on = f.id === current?.id;
              return (
                <button key={f.id} role="listitem" onClick={() => setSel(f.id)} aria-current={on}
                  className={cx("flex w-[200px] shrink-0 flex-col gap-1 rounded-xl border px-3.5 py-3 text-left transition",
                    on ? "border-transparent bg-band text-[#ffffff] dark:bg-[#1d4ed8]" : "border-slate-200 bg-white hover:border-brand")}>
                  <span className="flex items-center justify-between gap-2">
                    <span className="truncate text-[13px] font-bold">{label(f.field_key)}</span>
                    {f.critical && <span className={cx("rounded px-1 text-[10px] font-bold uppercase", on ? "bg-[#7f1d1d] text-[#fecaca]" : "bg-red-100 text-red-800")}>critical</span>}
                  </span>
                  <span className={cx("truncate text-xs", on ? "text-band-muted dark:text-[#dbeafe]" : "text-slate-600")}>{docName(f)}</span>
                  <span className={cx("text-xs font-bold", on ? "text-[#fca5a5] dark:text-[#ffffff]" : confTone(f.confidence))}>{Math.round(f.confidence * 100)}% sure</span>
                </button>
              );
            })}
          </div>
          {current && (
            <ReviewPanel key={current.id} f={current} canAct={can("write")} engagementId={e.id}
              onMove={(d) => { const n = items[Math.min(items.length - 1, Math.max(0, idx + d))]; if (n) setSel(n.id); }}
              onDone={() => {
                const next = items[idx + 1] ?? items[idx - 1];
                q.setData((p) => (p ?? []).filter((x) => x.id !== current.id));
                setDone((d) => d + 1);
                setSel(next?.id ?? null);
              }} />
          )}
        </>
      )}
    </div>
  );
}

function display(f: ReviewQueueItem) {
  if (f.data_type === "money") return formatINR(f.value_paise);
  if (f.data_type === "date") return fmtDate(f.value_date);
  return f.value_text ?? "—";
}

function ReviewPanel({ f, canAct, engagementId, onDone, onMove }: { f: ReviewQueueItem; canAct: boolean; engagementId: string; onDone: () => void; onMove: (d: number) => void }) {
  const ev = useQuery<Evidence>(() => api.review.evidence("field", f.id), [f.id]);
  const [mode, setMode] = useState<FieldAction | null>(null);
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<FieldAction | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const firstInput = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setValue(f.data_type === "money" ? (f.value_paise === null ? "" : formatINR(f.value_paise, { symbol: false })) : f.data_type === "date" ? f.value_date ?? "" : f.value_text ?? "");
  }, [f]);
  useEffect(() => { if (mode) firstInput.current?.querySelector("input")?.focus(); }, [mode]);

  async function act(action: FieldAction) {
    setBusy(action); setErr(null);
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
    } catch (e) { setErr(e); } finally { setBusy(null); }
  }

  // Keyboard review: Enter confirm · E correct · R reject · J/K next/previous · Esc cancel.
  const actRef = useRef(act);
  actRef.current = act;
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open], [aria-modal='true']")) return;
      const t = e.target as HTMLElement;
      const typing = t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable;
      if (e.key === "Escape" && mode) { e.preventDefault(); setMode(null); return; }
      if (typing || t.tagName === "BUTTON" || t.tagName === "A") return;
      if (!canAct && ["e", "E", "r", "R", "Enter"].includes(e.key)) return;
      if (e.key === "Enter" && !mode) { e.preventDefault(); void actRef.current("confirm"); }
      else if (e.key === "e" || e.key === "E") { e.preventDefault(); setMode("correct"); }
      else if (e.key === "r" || e.key === "R") { e.preventDefault(); setMode("reject"); }
      else if (e.key === "j" || e.key === "J" || e.key === "ArrowRight") { e.preventDefault(); onMove(1); }
      else if (e.key === "k" || e.key === "K" || e.key === "ArrowLeft") { e.preventDefault(); onMove(-1); }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mode, canAct, onMove]);

  let moneyErr: string | undefined;
  if (mode === "correct" && f.data_type === "money" && value) { try { parseINR(value); } catch { moneyErr = "Enter an amount like 1,23,456.78"; } }

  return (
    <div className="rounded-2xl">
      <div className="flex flex-wrap items-start justify-center gap-6">
        <div className="min-w-0 flex-[1_1_560px]">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <span>{docName(f)}{f.page_no ? ` · page ${f.page_no}` : ""}</span>
            <span>{f.extractor} · parser {f.parser_version}</span>
          </div>
          <div className="rounded-xl bg-slate-100 p-3 sm:p-5">
            {ev.loading ? <Loading label="Loading source page…" /> : ev.error ? <ErrorBox error={ev.error} /> : ev.data && <PageWithBox evidence={ev.data} />}
          </div>
        </div>

        <aside className="flex min-w-0 flex-[0_1_360px] flex-col gap-3.5">
          <div className="flex flex-col gap-2 rounded-2xl bg-[#2563eb] p-5 text-[#ffffff] dark:border dark:border-[#2a4a85] dark:bg-[#13284d]">
            <span className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-[#bfdbfe]">
              {label(f.field_key)} {f.critical && <span className="rounded bg-[#ffffff]/20 px-1.5 text-[10px] text-[#ffffff]">critical</span>}
            </span>
            <span className="break-words font-display text-3xl font-bold tracking-wide">
              {f.data_type === "money" ? <Amount paise={f.value_paise} ev={{ refType: "field", refId: f.id, label: f.field_key, engagementId }} /> : display(f)}
            </span>
            <span className="text-sm leading-relaxed text-[#dbeafe]">
              Read at {Math.round(f.confidence * 100)}% confidence.{f.review_reason ? ` ${f.review_reason}` : ""}
            </span>
          </div>
          {f.snippet && (
            <div className="rounded-2xl border border-slate-200 bg-white p-4">
              <p className="mb-1.5 text-xs font-bold text-slate-700">Words on the page</p>
              <p className="rounded-md bg-amber-50 px-2.5 py-2 font-mono text-[13px] text-amber-950">{f.snippet}</p>
            </div>
          )}
          {canAct && mode === "correct" && (
            <div ref={firstInput} className="space-y-2.5 rounded-2xl border border-slate-200 bg-white p-4">
              {f.data_type === "date"
                ? <TextField label="Correct date" type="date" value={value} onChange={(ev) => setValue(ev.target.value)} />
                : <TextField label={f.data_type === "money" ? "Correct amount (₹)" : "Correct value"} value={value} onChange={(ev) => setValue(ev.target.value)} inputMode={f.data_type === "money" ? "decimal" : undefined} error={moneyErr} />}
              <TextField label="Reason (recorded in the audit trail)" value={reason} onChange={(ev) => setReason(ev.target.value)} required
                onKeyDown={(ev) => { if (ev.key === "Enter" && reason && !moneyErr) void act("correct"); }} />
              <p className="text-xs text-slate-600">Press Enter in the reason box to save · Esc to cancel</p>
            </div>
          )}
          {canAct && mode === "reject" && (
            <div ref={firstInput} className="space-y-2.5 rounded-2xl border border-slate-200 bg-white p-4">
              <label className="text-sm font-medium" htmlFor="rej">Why is this value wrong or unusable?</label>
              <Input id="rej" value={reason} onChange={(ev) => setReason(ev.target.value)} onKeyDown={(ev) => { if (ev.key === "Enter" && reason) void act("reject"); }} />
              <p className="text-xs text-slate-600">Press Enter to reject · Esc to cancel</p>
            </div>
          )}
          <ErrorBox error={err} />
          {!canAct && <p className="text-sm text-slate-600">Your role can view but not change review items.</p>}
          <div className="rounded-2xl border border-slate-200 bg-white p-4"><CommentThread engagementId={engagementId} refType="field" refId={f.id} documentId={f.document.id} pageNo={f.page_no} compact /></div>
        </aside>
      </div>

      {canAct && (
        <div className="sticky bottom-0 z-20 -mx-4 mt-6 flex flex-wrap items-center justify-center gap-2.5 border-t border-band-line bg-band px-4 py-3.5 sm:-mx-6 sm:rounded-t-2xl" role="toolbar" aria-label="Decision">
          {mode === null ? (
            <>
              <DecisionButton tone="confirm" onClick={() => act("confirm")} busy={busy === "confirm"} k="Enter">Confirm</DecisionButton>
              <DecisionButton tone="neutral" onClick={() => setMode("correct")} k="E">Correct</DecisionButton>
              <DecisionButton tone="reject" onClick={() => setMode("reject")} k="R">Reject</DecisionButton>
            </>
          ) : mode === "correct" ? (
            <>
              <DecisionButton tone="confirm" onClick={() => act("correct")} busy={busy === "correct"} disabled={!reason || !!moneyErr}>Save correction</DecisionButton>
              <DecisionButton tone="neutral" onClick={() => setMode(null)} k="Esc">Cancel</DecisionButton>
            </>
          ) : (
            <>
              <DecisionButton tone="reject" onClick={() => act("reject")} busy={busy === "reject"} disabled={!reason}>Reject value</DecisionButton>
              <DecisionButton tone="neutral" onClick={() => setMode(null)} k="Esc">Cancel</DecisionButton>
            </>
          )}
          <span className="hidden w-full text-center text-xs text-band-muted md:block">J / K or ← → to move between fields · every decision is logged with your name</span>
        </div>
      )}
    </div>
  );
}

function DecisionButton({ tone, k, busy, children, ...rest }: React.ButtonHTMLAttributes<HTMLButtonElement> & { tone: "confirm" | "neutral" | "reject"; k?: string; busy?: boolean }) {
  return (
    <button type="button" {...rest} disabled={rest.disabled || busy}
      className={cx("inline-flex h-12 min-w-40 items-center justify-center gap-2.5 rounded-xl px-5 text-[15px] font-bold transition disabled:cursor-not-allowed disabled:opacity-50",
        tone === "confirm" ? "bg-[#22c55e] text-[#052e16] hover:bg-[#16a34a]" : tone === "reject" ? "border border-[#7f1d1d] bg-band-2 text-[#fca5a5]" : "border border-band-line bg-band-2 text-[#ffffff]")}>
      {busy && <Spinner className="h-4 w-4" />}
      {children}
      {k && <kbd className="rounded border border-current/40 px-1.5 py-0.5 font-sans text-[11px] font-semibold opacity-80">{k}</kbd>}
    </button>
  );
}

