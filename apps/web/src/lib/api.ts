"use client";
import { ApiError, createApiClient, type Download } from "@taxai/shared-ts";

// "same-origin": the web host proxies /v1 to the API (see API_PROXY_TARGET in next.config.ts).
const configured = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
export const API_URL = configured === "same-origin" ? "" : configured;

const DEMO_KEY = "taxai_demo_token";

/** Anonymous demo sessions (POST /demo/start) are carried as a bearer token in sessionStorage. */
export const demoSession = {
  get(): string | null {
    if (typeof window === "undefined") return null;
    try { return window.sessionStorage.getItem(DEMO_KEY); } catch { return null; }
  },
  set(token: string) { try { window.sessionStorage.setItem(DEMO_KEY, token); } catch { /* storage blocked */ } },
  clear() { try { window.sessionStorage.removeItem(DEMO_KEY); } catch { /* storage blocked */ } },
};

export const API_ERROR_EVENT = "taxai:api-error";

export const api = createApiClient({
  baseUrl: API_URL,
  auth: "cookie",
  getToken: () => demoSession.get(),
  onError: (err) => {
    if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent<ApiError>(API_ERROR_EVENT, { detail: err }));
  },
});

export { ApiError };

/** Save a downloaded file (works for cookie and bearer sessions, unlike a bare <a href>). */
export function saveDownload(d: Download, fallbackName: string) {
  const href = URL.createObjectURL(d.blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = d.filename || fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(href), 10_000);
}

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 0) return e.message;
    if (e.status === 403) return `You don't have permission to do this. ${e.message}`;
    if (e.status === 404) return `Not found. ${e.message === "Not Found" ? "This feature may not be available on the server yet." : e.message}`;
    if (e.status === 402) return `Not enough credits: ${e.message}. Top up in Settings → Billing.`;
    return e.message;
  }
  return e instanceof Error ? e.message : String(e);
}
