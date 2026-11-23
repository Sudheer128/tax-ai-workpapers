/**
 * Typed API client for /v1 (docs/API_CONTRACT.md). Bearer-token auth only (no cookies on mobile).
 * Kept framework-free so it can later be swapped for packages/shared-ts.
 */
import type * as T from "./types";

export class ApiError extends Error {
  status: number;
  detail: unknown;
  /** Blocking reasons for 409 responses (e.g. workpaper export blocked, maker-checker). */
  reasons: string[];
  constructor(status: number, detail: unknown) {
    super(ApiError.describe(status, detail));
    this.status = status;
    this.detail = detail;
    this.reasons = ApiError.reasonsOf(detail);
  }
  static reasonsOf(detail: unknown): string[] {
    if (detail && typeof detail === "object" && !Array.isArray(detail)) {
      const r = (detail as { reasons?: unknown }).reasons;
      if (Array.isArray(r)) return r.map(String);
    }
    return [];
  }
  static describe(status: number, detail: unknown): string {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      // FastAPI validation errors: [{loc, msg}]
      return detail
        .map((d) => (d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : String(d)))
        .join("; ");
    }
    if (detail && typeof detail === "object") {
      const o = detail as { message?: unknown; reasons?: unknown };
      if (typeof o.message === "string") return o.message;
      const r = ApiError.reasonsOf(detail);
      if (r.length) return r.join("; ");
    }
    return `Request failed (${status})`;
  }
}

export interface HttpOptions {
  baseUrl: string;
  getToken: () => string | null;
  /** Called on any 401. `detail` lets the caller tell "mfa required" from an expired/revoked session. */
  onUnauthorized?: (detail: string) => void;
}

const AUTH_RACE_RETRY_MS = 400;

type Query =Record<string, string | number | boolean | null | undefined>;

export function createHttp(opts: HttpOptions) {
  function url(path: string, query?: Query) {
    const qs = query
      ? Object.entries(query)
          .filter(([, v]) => v !== undefined && v !== null && v !== "")
          .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
          .join("&")
      : "";
    return `${opts.baseUrl}${path}${qs ? `?${qs}` : ""}`;
  }

  function authHeaders(): Record<string, string> {
    const t = opts.getToken();
    return t ? { Authorization: `Bearer ${t}` } : {};
  }

  async function raw(method: string, path: string, init: { body?: unknown; query?: Query } = {}) {
    const headers: Record<string, string> = { Accept: "application/json", ...authHeaders() };
    let body: BodyInit | undefined;
    if (init.body instanceof FormData) body = init.body;
    else if (init.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(init.body);
    }
    const send = () => fetch(url(path, init.query), { method, headers, body, credentials: "omit" });
    let res = await send();
    if (res.status === 401 && headers.Authorization && !(body instanceof FormData)) {
      // The current backend commits the DB transaction after the response is sent (FastAPI yield
      // dependency), so a request fired right after login / MFA can briefly see the old session
      // state. A 401 means nothing was executed, so one short retry is safe before treating it as a
      // real sign-out. (Core change request: commit before responding.)
      await new Promise((r) => setTimeout(r, AUTH_RACE_RETRY_MS));
      res = await send();
    }
    if (!res.ok) {
      let detail: unknown = undefined;
      try {
        detail = (await res.json()).detail;
      } catch {
        /* non-JSON error */
      }
      if (res.status === 401) opts.onUnauthorized?.(typeof detail === "string" ? detail : "");
      throw new ApiError(res.status, detail);
    }
    return res;
  }

  async function json<R>(method: string, path: string, init: { body?: unknown; query?: Query } = {}): Promise<R> {
    const res = await raw(method, path, init);
    if (res.status === 204) return undefined as R;
    const text = await res.text();
    return (text ? JSON.parse(text) : undefined) as R;
  }

  const notifyUnauthorized = (detail: string) => opts.onUnauthorized?.(detail);
  return { url, authHeaders, raw, json, notifyUnauthorized, baseUrl: opts.baseUrl };
}
export type Http = ReturnType<typeof createHttp>;

/** Accept either a bare array (contract default) or a wrapped list. */
export function asList<X>(v: unknown): X[] {
  if (Array.isArray(v)) return v as X[];
  if (v && typeof v === "object") {
    for (const k of ["items", "results", "suggestions", "data"]) {
      const inner = (v as Record<string, unknown>)[k];
      if (Array.isArray(inner)) return inner as X[];
    }
  }
  return [];
}

export function createApi(http: Http) {
  const g = <R>(p: string, query?: Query) => http.json<R>("GET", p, { query });
  const post = <R>(p: string, body?: unknown, query?: Query) => http.json<R>("POST", p, { body: body ?? {}, query });
  const patch = <R>(p: string, body: unknown) => http.json<R>("PATCH", p, { body });
  const list = async <X>(p: string, query?: Query) => asList<X>(await g<unknown>(p, query));

  return {
    http,
    auth: {
      login: (email: string, password: string) => post<T.LoginResponse>("/auth/login", { email, password }),
      mfaSetup: () => post<T.MfaSetupResponse>("/auth/mfa/setup"),
      mfaEnable: (code: string) => post<{ mfa_enabled: boolean }>("/auth/mfa/enable", { code }),
      mfaVerify: (code: string) => post<{ mfa_passed: boolean }>("/auth/mfa/verify", { code }),
      logout: () => post<{ ok: boolean }>("/auth/logout"),
      me: () => g<T.Me>("/auth/me"),
      switchFirm: (firmId: T.UUID) => post<{ firm_id: T.UUID }>(`/auth/switch-firm/${firmId}`),
    },
    firm: {
      members: () => list<T.Member>("/firm/members"),
      flags: () => g<Record<string, boolean>>("/firm/flags"),
    },
    clients: { list: () => list<T.Client>("/clients") },
    engagements: {
      list: () => list<T.Engagement>("/engagements"),
      get: (id: T.UUID) => g<T.Engagement>(`/engagements/${id}`),
      completeness: (id: T.UUID) => g<T.Completeness>(`/engagements/${id}/completeness`),
    },
    documents: {
      list: (engagementId: T.UUID) => list<T.TaxDocument>(`/engagements/${engagementId}/documents`),
      get: (id: T.UUID) => g<T.TaxDocument>(`/documents/${id}`),
      fields: (id: T.UUID) => list<T.ExtractedField>(`/documents/${id}/fields`),
      pages: (id: T.UUID) => list<T.PageInfo>(`/documents/${id}/pages`),
      retry: (id: T.UUID) => post<T.TaxDocument>(`/documents/${id}/retry`),
      pageImagePath: (id: T.UUID, pageNo: number) => `/documents/${id}/pages/${pageNo}/image`,
    },
    evidence: {
      get: (refType: T.EvidenceRefType, refId: T.UUID) => g<T.Evidence>(`/evidence/${refType}/${refId}`),
    },
    exceptions: {
      list: (engagementId: T.UUID, status?: string) =>
        list<T.ReconException>(`/engagements/${engagementId}/exceptions`, { status }),
      get: (id: T.UUID) => g<T.ReconException>(`/exceptions/${id}`),
      resolve: (id: T.UUID, disposition: string, reason: string, match_txn_id?: T.UUID) =>
        post<T.ReconException>(`/exceptions/${id}/resolve`, { disposition, reason, match_txn_id }),
      waive: (id: T.UUID, reason: string) => post<T.ReconException>(`/exceptions/${id}/waive`, { reason }),
      reopen: (id: T.UUID) => post<T.ReconException>(`/exceptions/${id}/reopen`),
      explain: (id: T.UUID) => post<T.AiExplanation | { ai_explanation: T.AiExplanation }>(`/exceptions/${id}/explain`),
    },
    workpapers: {
      list: (engagementId: T.UUID) => list<T.Workpaper>(`/engagements/${engagementId}/workpapers`),
      get: (id: T.UUID) => g<T.Workpaper>(`/workpapers/${id}`),
      submit: (id: T.UUID) => post<T.Workpaper>(`/workpapers/${id}/submit`),
      approve: (id: T.UUID) => post<T.Workpaper>(`/workpapers/${id}/approve`),
      reject: (id: T.UUID, reason: string) => post<T.Workpaper>(`/workpapers/${id}/reject`, { reason }),
      xlsxPath: (id: T.UUID) => `/workpapers/${id}/xlsx`,
      binderPath: (id: T.UUID) => `/workpapers/${id}/binder`,
    },
    ai: {
      ask: (engagementId: T.UUID, question: string) =>
        post<T.AskResponse>(`/engagements/${engagementId}/ask`, { question }),
      codingSuggestions: (engagementId: T.UUID) =>
        post<unknown>(`/engagements/${engagementId}/coding-suggestions`).then((r) => asList<T.CodingSuggestion>(r)),
      applyCoding: (items: T.CodingApplyItem[]) => post<unknown>("/coding-suggestions/apply", { items }),
    },
    checklist: {
      list: (engagementId: T.UUID) => list<T.ChecklistItem>(`/engagements/${engagementId}/checklist`),
      update: (id: T.UUID, status: string, waived_reason?: string) =>
        patch<T.ChecklistItem>(`/checklist/${id}`, { status, waived_reason }),
    },
    tasks: {
      mine: (overdue?: boolean) => list<T.Task>("/tasks", { mine: true, overdue: overdue ? true : undefined }),
      forEngagement: (engagementId: T.UUID) => list<T.Task>(`/engagements/${engagementId}/tasks`),
      update: (id: T.UUID, body: Partial<Pick<T.Task, "status" | "due_date" | "assignee_id">>) =>
        patch<T.Task>(`/tasks/${id}`, body),
    },
    comments: {
      list: (refType: string, refId: T.UUID) => list<T.Comment>("/comments", { ref_type: refType, ref_id: refId }),
      create: (body: T.CommentIn) => post<T.Comment>("/comments", body),
    },
    portal: {
      requests: () => list<T.PortalRequest>("/portal/requests"),
    },
    outbox: {
      list: () => list<T.OutboxMessage>("/outbox"),
      approve: (id: T.UUID) => post<T.OutboxMessage>(`/outbox/${id}/approve`),
    },
    demo: {
      start: () => post<T.DemoStartResponse>("/demo/start"),
      runSample: (engagementId: T.UUID) => post<unknown>(`/demo/${engagementId}/run-sample`),
    },
    devices: {
      register: (expo_push_token: string, platform: string) =>
        post<unknown>("/devices", { expo_push_token, platform }),
    },
  };
}
export type Api = ReturnType<typeof createApi>;
