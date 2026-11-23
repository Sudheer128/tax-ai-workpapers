"use client";
/**
 * Privacy-safe product analytics (F-064): event names + coarse props only (never document contents, names,
 * PANs or amounts), a random anonymous id, and a clear opt-out that also honours Do Not Track / GPC.
 */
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
function anonId(): string {
  try {
    let id = localStorage.getItem(ANON);
    if (!id) { id = crypto.randomUUID(); localStorage.setItem(ANON, id); }
    return id;
  } catch { return "anon"; }
}

export type FunnelEvent = "landing_view" | "demo_start" | "demo_analyzed" | "demo_export" | "sample_workbook_download" | "tool_bankrec_run"
  | "tool_checklist_view" | "signup_start" | "signup_complete" | "upload" | "review_action" | "export" | "referral_view" | "compare_view";

export function track(event: FunnelEvent, props: Record<string, string | number | boolean> = {}) {
  if (analyticsOptedOut()) return;
  api.platform.track({ event, props, anon_id: anonId() }).catch(() => { /* analytics must never break the UI */ });
}
