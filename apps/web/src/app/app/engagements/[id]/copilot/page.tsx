"use client";
import { useState, type FormEvent } from "react";
import Link from "next/link";
import type { AskOut, EvidenceSuggestion, MemoSource, ReviewMemo } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { useEngagement } from "@/lib/engagement";
import { useSession } from "@/lib/session";
import { Citations } from "@/components/citations";
import { useEvidence } from "@/components/evidence";
import { AiDraft, ApprovalBanner, Badge, Button, Card, ErrorBox, Loading, Textarea } from "@/components/ui";

export default function Copilot() {
  const { me } = useSession();
  const aiOff = me.firm.settings.ai_enabled === false;
  return (
    <div className="space-y-5">
      {aiOff && <div role="alert" className="rounded border border-slate-300 bg-slate-50 p-3 text-sm">AI features are switched off for this firm. A firm admin can enable them in <Link className="underline" href="/app/settings/ai">Settings → AI</Link>.</div>}
      <div className="grid gap-5 xl:grid-cols-2">
        <Ask />
        <div className="space-y-5"><Suggestions /><Memo /></div>
      </div>
    </div>
  );
}

function Ask() {
  const { engagement: e } = useEngagement();
  const [q, setQ] = useState("");
  const [history, setHistory] = useState<{ q: string; a: AskOut }[]>([]);
  const ask = useAction(async () => { const a = await api.ai.ask(e.id, q); setHistory((h) => [{ q, a }, ...h]); setQ(""); });
  return (
    <Card title="Ask your documents (F-031)">
      <p className="mb-2 text-sm text-slate-700">Answers come only from this engagement’s documents, with citations. If the documents don’t say, the copilot says so.</p>
      <form className="space-y-2" onSubmit={(ev: FormEvent) => { ev.preventDefault(); if (q.trim()) void ask.run(); }}>
        <label htmlFor="ask" className="sr-only">Question</label>
        <Textarea id="ask" rows={3} value={q} onChange={(ev) => setQ(ev.target.value)} placeholder="e.g. What TDS was deducted under 194J according to 26AS?" />
        <Button type="submit" busy={ask.busy} disabled={!q.trim()}>Ask</Button>
      </form>
      <ErrorBox error={ask.error} />
      <ul className="mt-4 space-y-4">
        {history.map((h, i) => (
          <li key={i} className="rounded-md border border-slate-200 p-3">
            <p className="text-sm font-medium text-slate-900">Q: {h.q}</p>
            {h.a.abstained ? (
              <div className="mt-2 rounded border border-slate-300 bg-slate-50 p-2 text-sm">
                <Badge>Not found in documents</Badge>
                <p className="mt-1">{h.a.answer || "The engagement documents don’t contain an answer to this. No answer was guessed."}</p>
                {h.a.reason && <p className="mt-1 text-xs text-slate-600">Why: {h.a.reason}</p>}
              </div>
            ) : (
              <div className="mt-2 text-sm"><AiDraft /><p className="mt-1 whitespace-pre-wrap">{h.a.answer}</p><Citations items={h.a.citations} engagementId={e.id} />{h.a.model && <p className="mt-1 text-[11px] text-slate-500">{h.a.model} via {h.a.route}{h.a.removed_unsupported ? ` · ${h.a.removed_unsupported} unsupported statements removed` : ""}</p>}</div>
            )}
            {!!h.a.unreviewed_documents_skipped && <p className="mt-1 text-xs text-amber-800">{h.a.unreviewed_documents_skipped} document{h.a.unreviewed_documents_skipped === 1 ? " is" : "s are"} still awaiting review and {h.a.unreviewed_documents_skipped === 1 ? "was" : "were"} not searched.</p>}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Suggestions() {
  const { engagement: e } = useEngagement();
  const q = useQuery<EvidenceSuggestion[]>(() => api.ai.evidenceSuggestions(e.id), [e.id]);
  const base = `/app/engagements/${e.id}`;
  return (
    <Card title="Missing-evidence suggestions (F-033)" actions={<Button size="sm" variant="ghost" onClick={() => q.reload()}>Refresh</Button>}>
      {q.loading ? <Loading /> : q.error ? <ErrorBox error={q.error} /> : (q.data ?? []).length === 0 ? <p className="text-sm text-slate-600">No open evidence gaps.</p> : (
        <ul className="space-y-2 text-sm">
          <li><AiDraft /></li>
          {q.data!.map((s) => {
            const href = s.gap.type === "exception" ? `${base}/exceptions?focus=${s.gap.id}` : `${base}/checklist`;
            return <li key={`${s.gap.type}-${s.gap.id}`} className="rounded border border-slate-200 p-2"><p>{s.suggestion}</p>{s.document_types.length > 0 && <p className="text-xs text-slate-600">Look for: {s.document_types.join(", ")}</p>}<p className="mt-1 text-xs text-slate-600">For {s.gap.type}: <Link className="underline" href={href}>{s.gap.label}</Link></p></li>;
          })}
        </ul>
      )}
    </Card>
  );
}

function Memo() {
  const { engagement: e } = useEngagement();
  const { open } = useEvidence();
  const past = useQuery<ReviewMemo[]>(() => api.ai.reviewMemos(e.id), [e.id]);
  const [memo, setMemo] = useState<ReviewMemo | null>(null);
  const gen = useAction(async () => { setMemo(await api.ai.reviewMemo(e.id)); await past.reload(); });
  const shown = memo ?? past.data?.[0] ?? null;
  const base = `/app/engagements/${e.id}`;
  const asText = (m: ReviewMemo) => [m.title, ...m.sections.flatMap((s) => [`\n${s.heading}`, ...s.statements.map((st) => `- ${st.text}`)])].join("\n");
  const source = (src: MemoSource) => {
    if (src.type === "field" || src.type === "transaction") return <button className="underline" onClick={() => open({ refType: src.type as "field" | "transaction", refId: src.id, label: src.label, engagementId: e.id })}>{src.label}</button>;
    const href = src.type === "exception" ? `${base}/exceptions?status=&focus=${src.id}` : src.type === "workpaper" ? `${base}/workpapers` : null;
    return href ? <Link className="underline" href={href}>{src.label}</Link> : <span>{src.label}</span>;
  };
  return (
    <Card title="Review memo draft (F-034)" actions={<Button size="sm" variant="secondary" onClick={() => gen.run()} busy={gen.busy}>{shown ? "Draft a new memo" : "Draft memo"}</Button>}>
      <ErrorBox error={gen.error ?? past.error} />
      {shown ? (
        <div className="space-y-2 text-sm">
          <ApprovalBanner status={shown.approved ? "approved" : "draft"} detail={shown.label} />
          <AiDraft />
          <div className="rounded border border-slate-200 bg-white p-3 leading-relaxed">
            <h3 className="font-semibold">{shown.title}</h3>
            {shown.sections.map((sec, i) => (
              <section key={i} className="mt-2">
                <h4 className="text-xs font-semibold uppercase text-slate-600">{sec.heading}</h4>
                <ul className="mt-1 list-disc space-y-1 pl-5">
                  {sec.statements.map((st, j) => <li key={j}>{st.text} {st.sources.length > 0 && <span className="text-xs text-slate-600">[{st.sources.map((src, k) => <span key={k}>{k > 0 && ", "}{source(src)}</span>)}]</span>}</li>)}
                </ul>
              </section>
            ))}
          </div>
          <p className="text-xs text-slate-600">Every statement links to validated evidence{shown.removed_statements ? `; ${shown.removed_statements} statements without supporting evidence were removed` : ""}. Inputs: {Object.entries(shown.inputs).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(", ")} · {shown.model} via {shown.route}</p>
          <Button size="sm" variant="ghost" onClick={() => navigator.clipboard?.writeText(asText(shown))}>Copy text</Button>
        </div>
      ) : <p className="text-sm text-slate-600">Drafts a workpaper review memo from resolved exceptions, verified fields and approved workpapers, with links back to the evidence.</p>}
    </Card>
  );
}
