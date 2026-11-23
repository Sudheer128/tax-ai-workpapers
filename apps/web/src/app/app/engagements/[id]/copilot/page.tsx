"use client";
import { useState, type FormEvent } from "react";
import Link from "next/link";
import type { AskOut, EvidenceSuggestion, ReviewMemo } from "@taxai/shared-ts";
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
              </div>
            ) : (
              <div className="mt-2 text-sm"><AiDraft /><p className="mt-1 whitespace-pre-wrap">{h.a.answer}</p><Citations items={h.a.citations} engagementId={e.id} /></div>
            )}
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
          {q.data!.map((s, i) => {
            const gap = typeof s.gap === "string" ? s.gap : s.gap?.label ?? s.gap?.type ?? "gap";
            const href = typeof s.gap === "object" && s.gap?.type === "exception" ? `${base}/exceptions?focus=${s.gap.ref_id}` : typeof s.gap === "object" && s.gap?.type === "checklist" ? `${base}/checklist` : `${base}/exceptions`;
            return <li key={s.id ?? i} className="rounded border border-slate-200 p-2"><p>{s.suggestion}</p><p className="mt-1 text-xs text-slate-600">For gap: <Link className="underline" href={href}>{gap}</Link></p></li>;
          })}
        </ul>
      )}
    </Card>
  );
}

function Memo() {
  const { engagement: e } = useEngagement();
  const { open } = useEvidence();
  const [memo, setMemo] = useState<ReviewMemo | null>(null);
  const gen = useAction(async () => setMemo(await api.ai.reviewMemo(e.id)));
  return (
    <Card title="Review memo draft (F-034)" actions={<Button size="sm" variant="secondary" onClick={() => gen.run()} busy={gen.busy}>{memo ? "Regenerate" : "Draft memo"}</Button>}>
      <ErrorBox error={gen.error} />
      {memo ? (
        <div className="space-y-2 text-sm">
          <ApprovalBanner status="draft" detail="AI draft — unapproved. Edit and approve it in your own review process." />
          <AiDraft />
          <div className="whitespace-pre-wrap rounded border border-slate-200 bg-white p-3 font-serif leading-relaxed">{memo.text}</div>
          {!!memo.links?.length && (
            <div><p className="text-xs font-semibold uppercase text-slate-600">Evidence links</p>
              <ul className="mt-1 space-y-1">{memo.links.map((l, i) => (
                <li key={i} className="flex items-center gap-2">
                  {l.valid === false ? <Badge tone="red">invalid link removed</Badge> : <Badge tone="green">validated</Badge>}
                  {l.valid !== false && (l.ref_type === "field" || l.ref_type === "transaction") && l.ref_id
                    ? <button className="underline" onClick={() => open({ refType: l.ref_type as "field" | "transaction", refId: l.ref_id!, label: l.label, engagementId: e.id })}>{l.label ?? "Open source"}</button>
                    : l.valid !== false && l.document_id ? <button className="underline" onClick={() => open({ documentId: l.document_id!, pageNo: l.page_no ?? 1, label: l.label, engagementId: e.id })}>{l.label ?? "Open source"}</button>
                    : <span>{l.label}</span>}
                </li>
              ))}</ul>
            </div>
          )}
          <Button size="sm" variant="ghost" onClick={() => navigator.clipboard?.writeText(memo.text)}>Copy text</Button>
        </div>
      ) : <p className="text-sm text-slate-600">Drafts a workpaper review memo from resolved and open exceptions, with links back to the evidence.</p>}
    </Card>
  );
}
