"use client";
import { useEffect, useState, type FormEvent } from "react";
import type { ResearchOut, ResearchSource } from "@taxai/shared-ts";
import { api } from "@/lib/api";
import { useAction, useQuery } from "@/lib/hooks";
import { fyOptions } from "@/lib/options";
import { AiDraft, Badge, Button, Card, ErrorBox, Loading, PageHeader, Select, Table, Textarea, fmtDate, td } from "@/components/ui";

function SourceMeta({ s }: { s: ResearchSource }) {
  const expired = s.effective_to && s.effective_to < new Date().toISOString().slice(0, 10);
  return (
    <span className="flex flex-wrap gap-1 text-xs">
      {s.effective_from && <Badge>from {fmtDate(s.effective_from)}</Badge>}
      {s.effective_to && <Badge tone={expired ? "red" : "slate"}>{expired ? "expired" : "until"} {fmtDate(s.effective_to)}</Badge>}
      <Badge tone={/^(reviewed|approved)/.test(s.review_status) ? "green" : "amber"}>{s.review_status}</Badge>
      {s.in_force === false && <Badge tone="red">not in force for this year</Badge>}
    </span>
  );
}

export default function Research() {
  const years = fyOptions(8);
  const [q, setQ] = useState("");
  const [ty, setTy] = useState(years[0]);
  const [hist, setHist] = useState<{ q: string; ty: string; a: ResearchOut }[]>([]);
  const sources = useQuery<ResearchSource[]>(() => api.ai.researchSources(ty), [ty]);
  const ask = useAction(async () => { const a = await api.ai.research(q, ty); setHist((h) => [{ q, ty, a }, ...h]); setQ(""); });
  // Questions typed into the search bar arrive as ?q=… and are pre-filled (not sent: research costs credits).
  useEffect(() => { const v = new URLSearchParams(window.location.search).get("q"); if (v) setQ(v); }, []);

  return (
    <div className="space-y-5">
      <PageHeader title="Law & rule research" subtitle="Answers cite the curated corpus (Acts, Rules, CBDT/CBIC circulars and notifications) with effective dates. Without a citation, the assistant abstains." />
      <div role="note" className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-950">Research aid only — not legal or tax advice. A qualified professional must review before relying on it.</div>
      <div className="grid gap-5 xl:grid-cols-[3fr_2fr]">
        <Card title="Ask">
          <form className="space-y-2" onSubmit={(ev: FormEvent) => { ev.preventDefault(); if (q.trim()) void ask.run(); }}>
            <label htmlFor="rq" className="sr-only">Question</label>
            <Textarea id="rq" rows={3} value={q} onChange={(ev) => setQ(ev.target.value)} placeholder="e.g. What is the TDS rate on professional fees and which section applies under the 2025 Act?" />
            <div className="flex flex-wrap items-center gap-2">
              <label className="text-sm">Tax year <Select value={ty} onChange={(ev) => setTy(ev.target.value)} className="ml-1 inline-block w-32">{years.map((y) => <option key={y}>{y}</option>)}</Select></label>
              <Button type="submit" busy={ask.busy} disabled={!q.trim()}>Research</Button>
            </div>
          </form>
          <ErrorBox error={ask.error} />
          <ul className="mt-4 space-y-4">
            {hist.map((h, i) => (
              <li key={i} className="rounded border border-slate-200 p-3 text-sm">
                <p className="font-medium">Q ({h.ty}): {h.q}</p>
                {h.a.abstained || h.a.citations.length === 0 ? (
                  <div className="mt-2 rounded bg-slate-50 p-2"><Badge>No cited answer</Badge><p className="mt-1">{h.a.answer || "The curated corpus has no source that answers this for the selected tax year, so no answer is given."}</p>{h.a.reason && <p className="text-xs text-slate-600">Why: {h.a.reason}</p>}</div>
                ) : (
                  <div className="mt-2"><AiDraft /><p className="mt-1 whitespace-pre-wrap">{h.a.answer}</p>
                    <ol className="mt-2 space-y-2">
                      {h.a.citations.map((c, j) => (
                        <li key={j} className="rounded border border-slate-200 bg-slate-50 p-2 text-xs">
                          <p className="font-semibold">[{j + 1}] <a className="underline" href={c.source_url} target="_blank" rel="noopener noreferrer">{c.title}</a> <span className="font-normal">· {c.act} s.{c.section} · {c.source_publisher}</span></p>
                          <p className="mt-1 italic">“{c.cited_text}”</p>
                          <div className="mt-1"><SourceMeta s={c} /></div>
                        </li>
                      ))}
                    </ol>
                    {h.a.warnings.length > 0 && <ul className="mt-2 list-disc pl-5 text-xs text-amber-900">{h.a.warnings.map((w, k) => <li key={k}>{w}</li>)}</ul>}
                    <p className="mt-2 text-xs text-slate-600">{h.a.disclaimer} Tax year {h.a.tax_year}{h.a.excluded_not_in_force ? ` · ${h.a.excluded_not_in_force} sources not in force that year were excluded` : ""}.</p>
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Corpus sources">
          {sources.loading ? <Loading /> : sources.error ? <ErrorBox error={sources.error} /> : (
            <Table head={["Source", "Status"]} caption="Research sources">
              {(sources.data ?? []).map((s) => <tr key={s.id}><td className={td}><a className="underline" href={s.source_url} target="_blank" rel="noopener noreferrer">{s.title}</a><span className="block text-xs text-slate-600">{s.act} s.{s.section} · corpus {s.corpus_version} · checked {fmtDate(s.last_checked)}</span></td><td className={td}><SourceMeta s={s} /></td></tr>)}
            </Table>
          )}
        </Card>
      </div>
    </div>
  );
}
