"use client";
/**
 * 3-step instant trial without signup (F-001, F-004, F-059, T-010):
 *   1. POST /demo/start            → anonymous synthetic workspace (token kept for this tab)
 *   2. POST /demo/{id}/run-sample  → upload the synthetic pack + analyze (classify, extract, reconcile) + build the workpaper
 *   3. GET  /demo/{id}/download    → the evidenced Excel workpaper
 * Uses synthetic documents only and says so.
 */
import { useState } from "react";
import Link from "next/link";
import { DOC_TERMINAL, type DemoState, type DemoStep } from "@taxai/shared-ts";
import { api, demoSession, saveDownload } from "@/lib/api";
import { Button, ErrorBox, Progress, Spinner, SyntheticBanner, cx, humanize } from "./ui";

type Phase = "idle" | "starting" | "running" | "ready" | "error";
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const ANON_KEY = "taxai_anon_id";

function anonId(): string | undefined {
  try {
    let v = localStorage.getItem(ANON_KEY);
    if (!v) { v = crypto.randomUUID(); localStorage.setItem(ANON_KEY, v); }
    return v;
  } catch { return undefined; }
}

const step = (s: DemoState | null, name: DemoStep["step"]) => s?.steps.find((x) => x.step === name);
const settled = (s: DemoState) => s.documents.length > 0 && s.documents.every((d) => DOC_TERMINAL.includes(d.status))
  && ["ready", "blocked", "fallback"].includes(step(s, "download")?.status ?? "");

export function DemoTrial() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [state, setState] = useState<DemoState | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [dl, setDl] = useState<string | null>(null);

  async function start() {
    setError(null); setState(null);
    try {
      setPhase("starting");
      const sp = new URLSearchParams(window.location.search);
      const utm = (k: string) => sp.get(k)?.slice(0, 40) || undefined;
      const s = await api.platform.demoStart({ anon_id: anonId(), utm_source: utm("utm_source"), utm_medium: utm("utm_medium"), utm_campaign: utm("utm_campaign") });
      demoSession.set(s.token);
      setPhase("running");
      let st = await api.platform.demoRunSample(s.engagement_id);
      setState(st);
      // With a background worker the pipeline finishes after run-sample returns: follow it (max ~2 min).
      for (let i = 0; i < 60 && !settled(st); i++) {
        await wait(2000);
        st = await api.platform.demoState(s.engagement_id);
        setState(st);
      }
      setPhase("ready");
    } catch (e) {
      setError(e);
      setPhase("error");
    }
  }

  async function download(kind: "xlsx" | "binder" | "csv") {
    if (!state) return;
    setDl(kind);
    try {
      const wid = state.workpaper_id;
      const d = kind === "xlsx" ? await api.platform.demoDownload(state.engagement_id)
        : kind === "binder" && wid ? await api.workpapers.binder(wid)
        : wid ? await api.workpapers.exceptionsCsv(wid) : null;
      if (d) saveDownload(d, kind === "xlsx" ? "sample-workpaper.xlsx" : kind === "binder" ? "sample-binder.pdf" : "sample-exceptions.csv");
    } catch (e) { setError(e); } finally { setDl(null); }
  }

  const up = step(state, "upload"), an = step(state, "analyze"), down = step(state, "download");
  const docs = state?.documents ?? [];
  const processed = docs.filter((d) => DOC_TERMINAL.includes(d.status)).length;
  const runs = an?.runs ?? [];
  const exceptions = runs.reduce((n, r) => n + (r.summary?.exceptions ?? 0), 0);
  const matched = runs.reduce((n, r) => n + (r.summary?.matched ?? 0), 0);
  const blocked = down?.status === "blocked" ? down.reasons ?? [] : [];
  const busy = phase === "starting" || phase === "running";

  const cards = [
    { n: 1, title: "Upload", done: up?.status === "done",
      body: !state ? (busy ? "Loading the synthetic sample pack…" : "Load a synthetic pack: bank statements, ledger, AIS, 26AS, Form 16 and more.")
        : `${up?.files?.filter((f) => f.ok).length ?? docs.length} synthetic documents received` },
    { n: 2, title: "Analyze", done: an?.status === "done" && processed === docs.length,
      body: !an || an.status === "pending" ? "Classify, extract with page evidence, tie out bank vs books and Form 16 vs 26AS."
        : `${processed}/${docs.length} documents analysed · ${runs.filter((r) => r.ok).length} reconciliations · ${matched} matched · ${exceptions} exceptions` },
    { n: 3, title: "Export", done: down?.status === "ready" || down?.status === "fallback",
      body: !down || down.status === "pending" ? "Download the evidenced Excel workpaper, PDF binder and exception CSV."
        : down.status === "ready" ? `Workpaper ready (${humanize(down.template_code ?? "workpaper")}, DRAFT)`
        : down.status === "blocked" ? "Export blocked until review — see reasons" : "Download ready" },
  ];
  const activeN = !state ? (busy ? 1 : 0) : cards.find((c) => !c.done)?.n ?? 4;

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm" data-testid="demo-trial">
      <SyntheticBanner>This trial runs on generated documents only. Please don’t upload real client data here.</SyntheticBanner>
      <ol className="mt-4 grid gap-3 sm:grid-cols-3" aria-label="Trial progress">
        {cards.map((s) => {
          const active = busy && activeN === s.n;
          return (
            <li key={s.n} aria-current={active ? "step" : undefined} data-testid={`demo-step-${s.title.toLowerCase()}`} data-done={s.done ? "true" : "false"}
              className={cx("rounded-lg border p-3", s.done ? "border-emerald-300 bg-emerald-50" : active ? "border-brand bg-blue-50" : "border-slate-200 bg-slate-50")}>
              <p className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <span className={cx("flex h-6 w-6 items-center justify-center rounded-full text-xs", s.done ? "bg-emerald-700 text-white" : active ? "bg-brand text-brand-ink" : "bg-slate-300 text-slate-800")}>{s.done ? "✓" : s.n}</span>
                {s.title}{active && <Spinner className="h-3.5 w-3.5" />}
              </p>
              <p className="mt-1 text-xs text-slate-700">{s.body}</p>
              {s.n === 2 && busy && docs.length > 0 && <div className="mt-2"><Progress value={processed / docs.length} label="Documents analysed" /></div>}
            </li>
          );
        })}
      </ol>
      <div aria-live="polite" className="mt-4 space-y-3">
        {(phase === "idle" || phase === "error") && (
          <Button size="lg" onClick={start}>{phase === "error" ? "Try again" : "Run the free sample — no signup"}</Button>
        )}
        {busy && <p className="flex items-center gap-2 text-sm text-slate-700"><Spinner />Processing the sample pack — this takes about a minute.</p>}
        <ErrorBox error={error} title="The trial could not finish" />
        {blocked.length > 0 && (
          <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
            <p className="font-semibold">Export is blocked until a reviewer resolves:</p>
            <ul className="list-disc pl-5">{blocked.map((b, i) => <li key={i}>{b}</li>)}</ul>
            <p className="mt-1">That gate is the point: nothing unresolved reaches a workpaper. Open the workspace to review them.</p>
          </div>
        )}
        {phase === "ready" && state && (
          <div className="flex flex-wrap items-center gap-2">
            {(down?.status === "ready" || down?.status === "fallback") && <Button size="lg" onClick={() => download("xlsx")} busy={dl === "xlsx"}>Download Excel workpaper</Button>}
            {state.workpaper_id && <>
              <Button variant="secondary" onClick={() => download("binder")} busy={dl === "binder"}>PDF binder</Button>
              <Button variant="secondary" onClick={() => download("csv")} busy={dl === "csv"}>Exceptions CSV</Button>
            </>}
            <Link href={`/app/engagements/${state.engagement_id}`} className="text-sm font-medium text-brand underline">Explore the evidence in the workspace →</Link>
          </div>
        )}
        {phase === "ready" && <p className="text-xs text-slate-600">Output is labelled DRAFT until a reviewer approves it. Like it? <Link className="underline" href="/signup">Create a firm account</Link> to use your own documents securely.</p>}
      </div>
    </div>
  );
}
