"use client";
/**
 * Privacy-safe product analytics (F-064): event names + coarse props only (never document contents, names,
 * PANs or amounts), a random anonymous id, and a clear opt-out that also honours Do Not Track / GPC.
 */
import type { AnalyticsEvent } from "@taxai/shared-ts";
import { api } from "./api";

const OPT_OUT = "taxai_analytics_optout";
const ANON = "taxai_anon_id";

export function analyticsOptedOut(): boolean {
  if (typeof window === "undefined") return true;
  try {
    const nav = navigator as Navigator & { globalPrivacyControl?: boolean };
    if (nav.doNotTrack === "1" || nav.globalPrivacyControl) return true;
    return localStorage.getItem(OPT_OUT) === "1";
  } catch { return true; }
}
export function setAnalyticsOptOut(v: boolean) {
  try { if (v) localStorage.setItem(OPT_OUT, "1"); else localStorage.removeItem(OPT_OUT); } catch { /* ignore */ }
}
function anonId(): string | undefined {
  try {
    let id = localStorage.getItem(ANON);
    if (!id) { id = crypto.randomUUID(); localStorage.setItem(ANON, id); }
    return id;
  } catch { return undefined; }
}

/** Only allowlisted names (AnalyticsEvent) and prop keys are accepted by the API; values must be short tokens or small numbers. */
export type FunnelEvent = AnalyticsEvent;
export type EventProps = Partial<Record<"step" | "source" | "channel" | "plan" | "status" | "engagement_type" | "doc_type" | "tax_law" | "platform"
  | "doc_count" | "page_count" | "duration_ms" | "is_demo" | "utm_source" | "utm_medium" | "utm_campaign" | "app_version" | "screen" | "kind" | "result", string | number | boolean>>;

export function track(event: FunnelEvent, props: EventProps = {}) {
  if (analyticsOptedOut()) return;
  api.platform.track({ event, props, anon_id: anonId() }).catch(() => { /* analytics must never break the UI */ });
}
