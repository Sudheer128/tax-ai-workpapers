"use client";
/** "Pulse" of an engagement: the few numbers the home tiles, work board and engagement band are built from. */
import { useEffect, useState } from "react";
import type { Completeness, DocumentSummary, Engagement, Workpaper } from "@taxai/shared-ts";
import { api } from "./api";

export interface Pulse {
  score: number | null;          // completeness 0–100
  docs: number;                  // documents received
  review: number;                // fields waiting for a person
  criticalReview: number;
  exceptions: number;            // open exceptions
  criticalExceptions: number;
  missing: number;               // checklist items still missing
  inReview: number;              // workpapers submitted, waiting for approval
  approved: number;
  workpapers: number;
}

export async function fetchPulse(eid: string): Promise<Pulse> {
  const [c, s, w] = await Promise.all([
    api.workpapers.completeness(eid).catch(() => null as Completeness | null),
    api.documents.summary(eid).catch(() => null as DocumentSummary | null),
    api.workpapers.list(eid).catch(() => [] as Workpaper[]),
  ]);
  const ex = c?.components.open_exceptions;
  return {
    score: c ? Math.round(c.score) : null,
    docs: s?.total ?? 0,
    review: s?.fields_needing_review ?? c?.components.unreviewed ?? 0,
    criticalReview: s?.critical_fields_needing_review ?? 0,
    exceptions: ex ? (ex.critical ?? 0) + (ex.high ?? 0) + (ex.medium ?? 0) + (ex.low ?? 0) : 0,
    criticalExceptions: ex?.critical ?? 0,
    missing: c?.components.missing.length ?? 0,
    inReview: w.filter((x) => x.status === "in_review").length,
    approved: w.filter((x) => x.status === "approved").length,
    workpapers: w.length,
  };
}

/** Pulse for many engagements at once (capped: the home screen only needs the active ones). */
export function usePulses(engagements: Engagement[] | undefined, cap = 12) {
  const [map, setMap] = useState<Record<string, Pulse>>({});
  const [loading, setLoading] = useState(true);
  const key = (engagements ?? []).slice(0, cap).map((e) => e.id).join(",");
  useEffect(() => {
    if (!engagements) return;
    let live = true;
    const ids = key ? key.split(",") : [];
    setLoading(true);
    Promise.all(ids.map(async (id) => [id, await fetchPulse(id)] as const))
      .then((rows) => { if (live) setMap(Object.fromEntries(rows)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return { pulses: map, loading };
}

/** The one thing to do next on an engagement, in plain words, with where to do it. */
export function nextStep(p: Pulse | undefined, base: string): { text: string; href: string; tone: "red" | "amber" | "blue" | "green" | "slate" } {
  if (!p) return { text: "Open", href: base, tone: "slate" };
  if (p.docs === 0) return { text: "Upload the client's documents", href: `${base}/documents`, tone: "slate" };
  if (p.criticalExceptions) return { text: `${p.criticalExceptions} critical exception${p.criticalExceptions === 1 ? "" : "s"} to settle`, href: `${base}/exceptions`, tone: "red" };
  if (p.review) return { text: `${p.review} field${p.review === 1 ? "" : "s"} to review`, href: `${base}/review`, tone: "amber" };
  if (p.exceptions) return { text: `${p.exceptions} open exception${p.exceptions === 1 ? "" : "s"}`, href: `${base}/exceptions`, tone: "amber" };
  if (p.inReview) return { text: "Workpaper waiting for approval", href: `${base}/workpapers`, tone: "blue" };
  if (p.missing) return { text: `${p.missing} checklist item${p.missing === 1 ? "" : "s"} missing`, href: `${base}/checklist`, tone: "slate" };
  if (p.approved) return { text: "Approved — ready to file", href: `${base}/workpapers`, tone: "green" };
  return { text: "Generate the workpaper", href: `${base}/workpapers`, tone: "blue" };
}
