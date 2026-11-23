"use client";
/**
 * 3-step instant trial without signup (F-001, F-004, F-059): POST /demo/start → POST /demo/{id}/run-sample →
 * download. Uses synthetic documents only and says so.
 */
import { useState } from "react";
import Link from "next/link";
import type { Document, ReconException, Workpaper } from "@taxai/shared-ts";
import { ApiError, api, demoSession, saveDownload } from "@/lib/api";
import { track } from "@/lib/analytics";
import { Button, ErrorBox, Progress, Spinner, SyntheticBanner, cx } from "./ui";

type Phase = "idle" | "uploading" | "analyzing" | "exporting" | "ready" | "error";
const TERMINAL = new Set(["ready", "needs_review", "rejected", "failed", "duplicate"]);
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function DemoTrial() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [eid, setEid] = useState<string | null>(null);
  const [docs, setDocs] = useState<Document[]>([]);
  const [exceptions, setExceptions] = useState<ReconException[]>([]);
  const [wp, setWp] = useState<Workpaper | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [blocked, setBlocked] = useState<string[]>([]);
  const [dl, setDl] = useState<string | null>(null);

  async function start() {
    setError(null); setBlocked([]); setWp(null); setDocs([]); setExceptions([]);
    try {
      setPhase("uploading");
      track("demo_start");
      const s = await api.platform.demoStart();
      demoSession.set(s.token);
      setEid(s.engagement_id);

      setPhase("analyzing");
      const run = await api.platform.demoRunSample(s.engagement_id);
      // Follow processing until every document reaches a terminal status (max ~2 min).
      let list: Document[] = [];
      for (let i = 0; i < 60; i++) {
        list = await api.documents.list(s.engagement_id);
        setDocs(list);
        if (list.length && list.every((d) => TERMINAL.has(d.status))) break;
        await wait(2000);
      }
      const exc = await api.recon.exceptions(s.engagement_id).catch(() => [] as ReconException[]);
      setExceptions(exc);
      track("demo_analyzed", { documents: list.length, exceptions: exc.length });

      setPhase("exporting");
      let w: Workpaper | null = (run && typeof run === "object" && "workpaper" in run && run.workpaper) ? run.workpaper as Workpaper : null;
      if (!w) {
        const wps = await api.workpapers.list(s.engagement_id).catch(() => [] as Workpaper[]);
        w = wps[0] ?? null;
      }
      if (!w) {
        const templates = await api.workpapers.templates();
        if (!templates.length) throw new Error("No workpaper templates are available on the server.");
        try {
          w = await api.workpapers.generate(s.engagement_id, templates[0].code);
        } catch (e) {
          if (e instanceof ApiError && e.status === 409) { setBlocked(e.reasons.length ? e.reasons : [e.message]); }
          else throw e;
        }
      }
      setWp(w);
      setPhase("ready");
    } catch (e) {
      setError(e);
      setPhase("error");
    }
  }

  async function download(kind: "xlsx" | "binder" | "csv") {
    if (!wp) return;
    setDl(kind);
    try {
      const d = kind === "xlsx" ? await api.workpapers.xlsx(wp.id) : kind === "binder" ? await api.workpapers.binder(wp.id) : await api.workpapers.exceptionsCsv(wp.id);
      saveDownload(d, kind === "xlsx" ? "sample-workpaper.xlsx" : kind === "binder" ? "sample-binder.pdf" : "sample-exceptions.csv");
      track("demo_export", { kind });
    } catch (e) { setError(e); } finally { setDl(null); }
  }

  const processed = docs.filter((d) => TERMINAL.has(d.status)).length;
  const step = phase === "idle" ? 0 : phase === "uploading" ? 1 : phase === "analyzing" ? 2 : phase === "exporting" ? 3 : phase === "ready" ? 4 : 0;
  const steps = [
    { n: 1, title: "Upload", body: phase === "idle" ? "Load a synthetic pack: bank statement, ledger, AIS, 26AS, Form 16." : docs.length ? `${docs.length} synthetic documents received` : "Loading synthetic sample pack…" },
    { n: 2, title: "Analyze", body: step < 2 ? "Classify, extract with page evidence, tie out bank vs books and AIS/26AS." : `${processed}/${docs.length || "…"} documents analysed · ${exceptions.length} exceptions found` },
    { n: 3, title: "Export", body: step < 3 ? "Download the evidenced Excel workpaper, PDF binder and exception CSV." : wp ? `Workpaper v${wp.version} ready (${wp.status === "approved" ? "APPROVED" : "DRAFT"})` : blocked.length ? "Export blocked until review — see reasons" : "Building workpaper…" },
  ];

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <SyntheticBanner>This trial runs on generated documents only. Please don’t upload real client data here.</SyntheticBanner>
      <ol className="mt-4 grid gap-3 sm:grid-cols-3" aria-label="Trial progress">
        {steps.map((s) => {
          const done = step > s.n || (s.n === 3 && phase === "ready");
          const active = step === s.n && phase !== "ready";
          return (
            <li key={s.n} aria-current={active ? "step" : undefined}
              className={cx("rounded-lg border p-3", done ? "border-emerald-300 bg-emerald-50" : active ? "border-brand bg-blue-50" : "border-slate-200 bg-slate-50")}>
              <p className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                <span className={cx("flex h-6 w-6 items-center justify-center rounded-full text-xs", done ? "bg-emerald-700 text-white" : active ? "bg-brand text-brand-ink" : "bg-slate-300 text-slate-800")}>{done ? "✓" : s.n}</span>
                {s.title}{active && <Spinner className="h-3.5 w-3.5" />}
              </p>
              <p className="mt-1 text-xs text-slate-700">{s.body}</p>
              {s.n === 2 && active && docs.length > 0 && <div className="mt-2"><Progress value={processed / docs.length} label="Documents analysed" /></div>}
            </li>
          );
        })}
      </ol>
      <div aria-live="polite" className="mt-4 space-y-3">
        {(phase === "idle" || phase === "error") && (
          <Button size="lg" onClick={start}>{phase === "error" ? "Try again" : "Run the free sample — no signup"}</Button>
        )}
        <ErrorBox error={error} title="The trial could not finish" />
        {blocked.length > 0 && (
          <div className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
            <p className="font-semibold">Export is blocked until a reviewer resolves:</p>
            <ul className="list-disc pl-5">{blocked.map((b, i) => <li key={i}>{b}</li>)}</ul>
            <p className="mt-1">That gate is the point: nothing unresolved reaches a workpaper. Open the workspace to review them.</p>
          </div>
        )}
        {phase === "ready" && (
          <div className="flex flex-wrap items-center gap-2">
            {wp && <>
              <Button size="lg" onClick={() => download("xlsx")} busy={dl === "xlsx"}>Download Excel workpaper</Button>
              <Button variant="secondary" onClick={() => download("binder")} busy={dl === "binder"}>PDF binder</Button>
              <Button variant="secondary" onClick={() => download("csv")} busy={dl === "csv"}>Exceptions CSV</Button>
            </>}
            {eid && <Link href={`/app/engagements/${eid}`} className="text-sm font-medium text-brand underline">Explore the evidence in the workspace →</Link>}
          </div>
        )}
        {phase === "ready" && <p className="text-xs text-slate-600">Output is labelled DRAFT until a reviewer approves it. Like it? <Link className="underline" href="/signup">Create a firm account</Link> to use your own documents securely.</p>}
      </div>
    </div>
  );
}
