/**
 * Small fetch-based client for API contract v1.
 *  - Web: `auth: "cookie"` (session cookie `taxai_session`, `credentials: "include"`).
 *  - Mobile / API: `auth: "bearer"` with `getToken()` (e.g. expo-secure-store).
 * In cookie mode a token returned by `getToken()` is still sent as a bearer header; the web app uses this
 * for the anonymous demo session (POST /demo/start returns a token).
 */
import type * as M from "./models";

export type AuthMode = "cookie" | "bearer";

export interface ApiClientOptions {
  /** Server origin, e.g. "http://localhost:8000". The client appends "/v1". */
  baseUrl: string;
  auth: AuthMode;
  getToken?: () => string | null | undefined | Promise<string | null | undefined>;
  /** Called for every non-2xx response before the error is thrown (global 401/402/403 handling). */
  onError?: (err: ApiError) => void;
  fetchImpl?: typeof fetch;
}

/** Normalised API error. `reasons` is filled for 409 export-blocked responses (and any list-shaped detail). */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly reasons: string[];
  constructor(status: number, detail: unknown) {
    super(ApiError.messageOf(status, detail));
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.reasons = ApiError.reasonsOf(detail);
  }
  get isAuth() { return this.status === 401; }
  /** 401 whose detail says the session still needs MFA ("mfa required"). */
  get needsMfa() { return this.status === 401 && /mfa/i.test(String(typeof this.detail === "string" ? this.detail : "")); }
  get isForbidden() { return this.status === 403; }
  get isPaymentRequired() { return this.status === 402; }
  get isConflict() { return this.status === 409; }

  static messageOf(status: number, detail: unknown): string {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail.map((d) => (typeof d === "string" ? d : d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : JSON.stringify(d))).join("; ");
    }
    if (detail && typeof detail === "object") {
      const o = detail as Record<string, unknown>;
      if (typeof o.message === "string") return o.message;
      if (Array.isArray(o.reasons)) return o.reasons.map(String).join("; ");
    }
    return `Request failed (${status})`;
  }
  static reasonsOf(detail: unknown): string[] {
    if (Array.isArray(detail)) return detail.map((d) => (typeof d === "string" ? d : d && typeof d === "object" && "msg" in d ? String((d as { msg: unknown }).msg) : JSON.stringify(d)));
    if (detail && typeof detail === "object") {
      const r = (detail as Record<string, unknown>).reasons ?? (detail as Record<string, unknown>).blocked_reasons;
      if (Array.isArray(r)) return r.map((x) => (typeof x === "string" ? x : x && typeof x === "object" && "message" in x ? String((x as { message: unknown }).message) : JSON.stringify(x)));
    }
    return [];
  }
}

type Query = Record<string, string | number | boolean | null | undefined>;
interface ReqOpts { query?: Query; body?: unknown; form?: FormData; signal?: AbortSignal; headers?: Record<string, string> }

export interface Download { blob: Blob; filename: string | null; contentType: string | null }

/** File for upload: a browser File/Blob, or a React Native `{uri, name, type}` descriptor. */
export type UploadFile = Blob | { uri: string; name: string; type: string };
export interface UploadOptions { source?: M.DocSource; entityId?: string | null; onProgress?: (fraction: number) => void; signal?: AbortSignal }

function qs(query?: Query): string {
  if (!query) return "";
  const p = Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== "");
  if (!p.length) return "";
  return "?" + p.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`).join("&");
}

function filenameFrom(cd: string | null): string | null {
  if (!cd) return null;
  const star = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(cd);
  if (star) return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ""));
  const m = /filename="?([^";]+)"?/i.exec(cd);
  return m ? m[1] : null;
}

export function createApiClient(opts: ApiClientOptions) {
  const base = opts.baseUrl.replace(/\/+$/, "");
  const root = `${base}/v1`;
  const doFetch = opts.fetchImpl ?? ((...a: Parameters<typeof fetch>) => fetch(...a));

  /** Absolute URL for an API path ("/documents/x/file") or a server-relative URL ("/v1/..."). */
  function url(path: string, query?: Query): string {
    if (/^https?:\/\//i.test(path)) return path + qs(query);
    if (path.startsWith("/v1/")) return base + path + qs(query);
    return root + (path.startsWith("/") ? path : `/${path}`) + qs(query);
  }

  async function headers(extra?: Record<string, string>): Promise<Record<string, string>> {
    const h: Record<string, string> = { Accept: "application/json", ...extra };
    const tok = opts.getToken ? await opts.getToken() : null;
    if (tok) h.Authorization = `Bearer ${tok}`;
    return h;
  }

  async function fail(res: Response): Promise<never> {
    let detail: unknown = null;
    try {
      const body = (await res.json()) as M.ApiErrorBody;
      detail = body?.detail ?? body;
    } catch {
      detail = res.statusText || null;
    }
    const err = new ApiError(res.status, detail);
    opts.onError?.(err);
    throw err;
  }

  async function raw(method: string, path: string, o: ReqOpts = {}): Promise<Response> {
    const h = await headers(o.headers);
    let body: BodyInit | undefined;
    if (o.form) body = o.form;
    else if (o.body !== undefined) {
      h["Content-Type"] = "application/json";
      body = JSON.stringify(o.body);
    }
    let res: Response;
    try {
      res = await doFetch(url(path, o.query), {
        method, headers: h, body, signal: o.signal,
        credentials: opts.auth === "cookie" ? "include" : "omit",
      });
    } catch (e) {
      if ((e as Error)?.name === "AbortError") throw e;
      const err = new ApiError(0, "Cannot reach the server. Check your connection and that the API is running.");
      opts.onError?.(err);
      throw err;
    }
    if (!res.ok) await fail(res);
    return res;
  }

  async function req<T>(method: string, path: string, o: ReqOpts = {}): Promise<T> {
    const res = await raw(method, path, o);
    if (res.status === 204) return undefined as T;
    const ct = res.headers.get("content-type") ?? "";
    return (ct.includes("json") ? await res.json() : await res.text()) as T;
  }

  async function download(path: string, query?: Query): Promise<Download> {
    const res = await raw("GET", path, { query, headers: { Accept: "*/*" } });
    return { blob: await res.blob(), filename: filenameFrom(res.headers.get("content-disposition")), contentType: res.headers.get("content-type") };
  }

  const get = <T>(p: string, query?: Query) => req<T>("GET", p, { query });
  const post = <T>(p: string, body?: unknown, query?: Query) => req<T>("POST", p, { body: body ?? {}, query });
  const patch = <T>(p: string, body: unknown) => req<T>("PATCH", p, { body });
  const put = <T>(p: string, body?: unknown, query?: Query) => req<T>("PUT", p, { body, query });
  const del = <T>(p: string) => req<T>("DELETE", p);
  const id = encodeURIComponent;

  /** Upload one file with progress (XHR when available so progress events work in browsers and React Native). */
  async function uploadOne(engagementId: string, file: UploadFile, name: string, o: UploadOptions = {}): Promise<M.UploadOut> {
    const form = new FormData();
    form.append("files", file as Blob, name);
    form.append("source", o.source ?? "upload");
    if (o.entityId) form.append("entity_id", o.entityId);
    const target = url(`/engagements/${id(engagementId)}/documents`);
    if (typeof XMLHttpRequest === "undefined") return req<M.UploadOut>("POST", `/engagements/${id(engagementId)}/documents`, { form, signal: o.signal });
    const h = await headers();
    return new Promise<M.UploadOut>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", target);
      xhr.withCredentials = opts.auth === "cookie";
      for (const [k, v] of Object.entries(h)) xhr.setRequestHeader(k, v);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) o.onProgress?.(e.loaded / e.total); };
      xhr.onload = () => {
        let parsed: unknown = null;
        try { parsed = JSON.parse(xhr.responseText); } catch { parsed = xhr.responseText; }
        if (xhr.status >= 200 && xhr.status < 300) { o.onProgress?.(1); resolve(parsed as M.UploadOut); return; }
        const err = new ApiError(xhr.status, (parsed as M.ApiErrorBody)?.detail ?? parsed);
        opts.onError?.(err);
        reject(err);
      };
      xhr.onerror = () => { const err = new ApiError(0, "Network error during upload"); opts.onError?.(err); reject(err); };
      xhr.onabort = () => reject(Object.assign(new Error("Upload cancelled"), { name: "AbortError" }));
      o.signal?.addEventListener("abort", () => xhr.abort());
      xhr.send(form);
    });
  }

  return {
    url, req, raw, download, get, post, patch, put, del,

    auth: {
      signup: (b: M.SignupIn) => post<M.SignupOut>("/auth/signup", b),
      login: (b: M.LoginIn) => post<M.LoginOut>("/auth/login", b),
      mfaSetup: () => post<M.MfaSetupOut>("/auth/mfa/setup"),
      mfaEnable: (code: string) => post<{ mfa_enabled: true }>("/auth/mfa/enable", { code }),
      mfaVerify: (code: string) => post<{ mfa_passed: true }>("/auth/mfa/verify", { code }),
      logout: () => post<{ ok: true }>("/auth/logout"),
      me: () => get<M.Me>("/auth/me"),
      switchFirm: (firmId: string) => post<{ firm_id: string }>(`/auth/switch-firm/${id(firmId)}`),
      invite: (b: M.InvitationIn) => post<M.InvitationOut>("/auth/invitations", b),
      acceptInvite: (b: M.AcceptInviteIn) => post<M.AcceptInviteOut>("/auth/accept-invite", b),
    },

    clients: {
      list: () => get<M.Client[]>("/clients"),
      create: (b: M.ClientIn) => post<M.Client>("/clients", b),
      entities: (clientId: string) => get<M.Entity[]>(`/clients/${id(clientId)}/entities`),
      createEntity: (clientId: string, b: M.EntityIn) => post<{ id: string }>(`/clients/${id(clientId)}/entities`, b),
    },

    engagements: {
      list: (clientId?: string) => get<M.Engagement[]>("/engagements", { client_id: clientId }),
      create: (b: M.EngagementIn) => post<M.Engagement>("/engagements", b),
      get: (eid: string) => get<M.Engagement>(`/engagements/${id(eid)}`),
    },

    firm: {
      members: () => get<M.Member[]>("/firm/members"),
      updateSettings: (b: M.SettingsPatch) => patch<M.FirmSettings>("/firm/settings", b),
      flags: () => get<M.FeatureFlags>("/firm/flags"),
      setFlag: (key: string, enabled: boolean) => put<Record<string, boolean>>(`/firm/flags/${id(key)}`, undefined, { enabled }),
      audit: (q: { entity_type?: string; entity_id?: string; limit?: number } = {}) => get<M.AuditEvent[]>("/audit", q),
      branding: () => get<M.Branding>("/firm/branding"),
      setBranding: (b: Partial<M.Branding>) => put<M.Branding>("/firm/branding", b),
    },

    documents: {
      list: (eid: string) => get<M.Document[]>(`/engagements/${id(eid)}/documents`),
      upload: uploadOne,
      get: (did: string) => get<M.Document>(`/documents/${id(did)}`),
      file: (did: string) => download(`/documents/${id(did)}/file`),
      pages: (did: string) => get<M.PageInfo[]>(`/documents/${id(did)}/pages`),
      page: (did: string, n: number) => get<M.PageDetail>(`/documents/${id(did)}/pages/${n}`),
      pageImageUrl: (did: string, n: number) => url(`/documents/${id(did)}/pages/${n}/image`),
      retry: (did: string) => post<M.Document>(`/documents/${id(did)}/retry`),
      update: (did: string, b: M.DocPatch) => patch<M.Document>(`/documents/${id(did)}`, b),
      resolveDuplicate: (did: string, action: M.DuplicateAction) => post<M.Document>(`/documents/${id(did)}/resolve-duplicate`, { action }),
      fields: (did: string) => get<M.ExtractedField[]>(`/documents/${id(did)}/fields`),
      anomalies: (did: string) => get<M.Anomaly[]>(`/documents/${id(did)}/anomalies`),
      summary: (eid: string) => get<M.DocumentSummary>(`/engagements/${id(eid)}/document-summary`),
    },

    review: {
      queue: (eid: string) => get<M.ReviewQueueItem[]>(`/engagements/${id(eid)}/review-queue`),
      updateField: (fid: string, b: M.FieldPatch) => patch<M.ExtractedField>(`/fields/${id(fid)}`, b),
      evidence: (refType: M.EvidenceRefType, refId: string) => get<M.Evidence>(`/evidence/${refType}/${id(refId)}`),
      evalsLatest: () => get<M.EvalResult>("/evals/latest"),
      evalsRun: () => post<M.EvalResult>("/evals/run"),
    },

    recon: {
      transactions: (eid: string, sourceKind?: M.SourceKind) => get<M.Transaction[]>(`/engagements/${id(eid)}/transactions`, { source_kind: sourceKind }),
      updateTransaction: (tid: string, b: M.TransactionPatch) => patch<M.Transaction>(`/transactions/${id(tid)}`, b),
      run: (eid: string, kind: M.ReconKind) => post<M.ReconRun>(`/engagements/${id(eid)}/reconciliations`, { kind }),
      runs: (eid: string) => get<M.ReconRun[]>(`/engagements/${id(eid)}/reconciliations`),
      getRun: (rid: string) => get<M.ReconRun>(`/reconciliations/${id(rid)}`),
      matches: (rid: string) => get<M.Match[]>(`/reconciliations/${id(rid)}/matches`),
      exceptions: (eid: string, q: { status?: string; kind?: string } = {}) => get<M.ReconException[]>(`/engagements/${id(eid)}/exceptions`, q),
      getException: (xid: string) => get<M.ReconException>(`/exceptions/${id(xid)}`),
      resolve: (xid: string, b: M.ResolveIn) => post<M.ReconException>(`/exceptions/${id(xid)}/resolve`, b),
      waive: (xid: string, reason: string) => post<M.ReconException>(`/exceptions/${id(xid)}/waive`, { reason }),
      reopen: (xid: string) => post<M.ReconException>(`/exceptions/${id(xid)}/reopen`),
      updateException: (xid: string, b: M.ExceptionPatch) => patch<M.ReconException>(`/exceptions/${id(xid)}`, b),
      explain: (xid: string) => post<M.AIExplanation | { ai_explanation: M.AIExplanation }>(`/exceptions/${id(xid)}/explain`),
      rulePacks: () => get<M.RulePack[]>("/rule-packs"),
      rulePack: (code: string) => get<M.RulePack>(`/rule-packs/${id(code)}`),
    },

    workpapers: {
      templates: () => get<M.Template[]>("/templates"),
      template: (code: string) => get<M.Template>(`/templates/${id(code)}`),
      generate: (eid: string, templateCode: string) => post<M.Workpaper>(`/engagements/${id(eid)}/workpapers`, { template_code: templateCode }),
      list: (eid: string) => get<M.Workpaper[]>(`/engagements/${id(eid)}/workpapers`),
      get: (wid: string) => get<M.Workpaper>(`/workpapers/${id(wid)}`),
      xlsx: (wid: string) => download(`/workpapers/${id(wid)}/xlsx`),
      binder: (wid: string) => download(`/workpapers/${id(wid)}/binder`),
      exceptionsCsv: (wid: string) => download(`/workpapers/${id(wid)}/exceptions.csv`),
      submit: (wid: string) => post<M.Workpaper>(`/workpapers/${id(wid)}/submit`),
      approve: (wid: string) => post<M.Workpaper>(`/workpapers/${id(wid)}/approve`),
      reject: (wid: string, reason: string) => post<M.Workpaper>(`/workpapers/${id(wid)}/reject`, { reason }),
      reproduce: (wid: string) => post<M.ReproduceOut>(`/workpapers/${id(wid)}/reproduce`),
      completeness: (eid: string) => get<M.Completeness>(`/engagements/${id(eid)}/completeness`),
      rollForward: (eid: string, fromEngagementId: string) => post<unknown>(`/engagements/${id(eid)}/roll-forward`, { from_engagement_id: fromEngagementId }),
      schedule: (eid: string, code: string) => get<M.Schedule>(`/engagements/${id(eid)}/schedules/${id(code)}`),
      consolidation: (eid: string) => post<Record<string, unknown>>(`/engagements/${id(eid)}/consolidation`),
      compose: (description: string) => post<M.ComposeOut>("/templates/compose", { description }),
      marketplace: () => get<M.MarketplaceTemplate[]>("/marketplace/templates"),
      submitToMarketplace: (b: Record<string, unknown>) => post<M.MarketplaceTemplate>("/marketplace/templates", b),
      reviewMarketplace: (tid: string, decision: "approve" | "reject") => post<M.MarketplaceTemplate>(`/marketplace/templates/${id(tid)}/review`, { decision }),
    },

    ai: {
      ask: (eid: string, question: string) => post<M.AskOut>(`/engagements/${id(eid)}/ask`, { question }),
      evidenceSuggestions: (eid: string) => get<M.EvidenceSuggestion[]>(`/engagements/${id(eid)}/evidence-suggestions`),
      reviewMemo: (eid: string) => post<M.ReviewMemo>(`/engagements/${id(eid)}/review-memo`),
      checklistAdvice: (eid: string) => get<M.ChecklistAdvice>(`/engagements/${id(eid)}/checklist-advice`),
      outreachDraft: (eid: string) => post<M.OutboxMessage>(`/engagements/${id(eid)}/outreach-draft`),
      codingSuggestions: (eid: string) => post<M.CodingSuggestion[] | { suggestions: M.CodingSuggestion[] }>(`/engagements/${id(eid)}/coding-suggestions`),
      applyCoding: (b: M.CodingApplyIn) => post<unknown>("/coding-suggestions/apply", b),
      research: (question: string, taxYear?: string) => post<M.ResearchOut>("/research/ask", { question, tax_year: taxYear || undefined }),
      researchSources: () => get<M.ResearchSource[]>("/research/sources"),
      scenarios: (eid: string, assumptions: Record<string, unknown>) => post<M.ScenarioOut>(`/engagements/${id(eid)}/scenarios`, { assumptions }),
      routes: () => get<M.AIRoute[]>("/ai/routes"),
      setRoutes: (routes: M.AIRoute[]) => put<M.AIRoute[]>("/ai/routes", routes),
      usage: () => get<M.AIUsage>("/ai/usage"),
    },

    platform: {
      checklist: (eid: string) => get<M.ChecklistItem[]>(`/engagements/${id(eid)}/checklist`),
      addChecklistItem: (eid: string, b: { code: string; label: string; required?: boolean }) => post<M.ChecklistItem>(`/engagements/${id(eid)}/checklist`, b),
      updateChecklistItem: (cid: string, b: { status: M.ChecklistStatus; waived_reason?: string }) => patch<M.ChecklistItem>(`/checklist/${id(cid)}`, b),
      tasks: (eid: string) => get<M.Task[]>(`/engagements/${id(eid)}/tasks`),
      createTask: (eid: string, b: M.TaskIn) => post<M.Task>(`/engagements/${id(eid)}/tasks`, b),
      updateTask: (tid: string, b: Partial<M.TaskIn> & { status?: string }) => patch<M.Task>(`/tasks/${id(tid)}`, b),
      myTasks: (q: { mine?: boolean; overdue?: boolean } = {}) => get<M.Task[]>("/tasks", q),
      comments: (refType: string, refId: string) => get<M.Comment[]>("/comments", { ref_type: refType, ref_id: refId }),
      addComment: (b: M.CommentIn) => post<M.Comment>("/comments", b),
      portalRequests: () => get<M.PortalRequest[]>("/portal/requests"),
      createPortalRequest: (b: { engagement_id: string; title: string; checklist_item_ids: string[] }) => post<M.PortalRequest>("/portal/requests", b),
      portalUpload: (rid: string, files: { file: UploadFile; name: string }[]) => {
        const form = new FormData();
        for (const f of files) form.append("files", f.file as Blob, f.name);
        return req<M.UploadOut>("POST", `/portal/requests/${id(rid)}/upload`, { form });
      },
      outbox: () => get<M.OutboxMessage[]>("/outbox"),
      createOutbox: (b: Partial<M.OutboxMessage>) => post<M.OutboxMessage>("/outbox", b),
      approveOutbox: (oid: string) => post<M.OutboxMessage>(`/outbox/${id(oid)}/approve`),
      sendOutbox: (oid: string) => post<M.OutboxMessage>(`/outbox/${id(oid)}/send`),
      createShareLink: (engagementId: string, expiresHours: number) => post<M.ShareLinkOut>("/share-links", { engagement_id: engagementId, expires_hours: expiresHours }),
      revokeShareLink: (sid: string) => del<unknown>(`/share-links/${id(sid)}`),
      publicShare: (token: string) => get<M.PublicShare>(`/public/share/${id(token)}`),
      billingUsage: () => get<M.BillingUsage>("/billing/usage"),
      billingPlan: () => get<M.BillingPlan>("/billing/plan"),
      checkout: (b: Record<string, unknown> = {}) => post<{ url?: string; [k: string]: unknown }>("/billing/checkout", b),
      demoStart: () => post<M.DemoStartOut>("/demo/start"),
      demoRunSample: (eid: string) => post<M.DemoRunOut>(`/demo/${id(eid)}/run-sample`),
      sampleWorkbook: () => download("/public/sample-workbook"),
      publicChecklist: (type: string, fy: string) => get<M.PublicChecklist>("/public/tools/checklist", { type, fy }),
      publicBankRec: (files: { bank?: Blob; ledger?: Blob } | "sample") => {
        if (files === "sample") return req<M.PublicBankRecResult>("POST", "/public/tools/bank-reconciliation", { query: { sample: true }, form: new FormData() });
        const form = new FormData();
        if (files.bank) form.append("bank", files.bank, "bank.csv");
        if (files.ledger) form.append("ledger", files.ledger, "ledger.csv");
        return req<M.PublicBankRecResult>("POST", "/public/tools/bank-reconciliation", { form });
      },
      track: (b: M.AnalyticsEventIn) => post<unknown>("/analytics/events", b),
      funnel: () => get<M.Funnel>("/analytics/funnel"),
      kpis: () => get<M.Kpi[] | Record<string, unknown>>("/kpis"),
      referrals: () => get<M.Referral[]>("/referrals"),
      createReferral: (b: Record<string, unknown> = {}) => post<M.Referral>("/referrals", b),
      referral: (code: string) => get<M.ReferralLanding>(`/referrals/${id(code)}`),
      registerDevice: (b: M.DeviceIn) => post<unknown>("/devices", b),
    },

    integ: {
      importMappings: () => get<M.ImportMapping[]>("/import-mappings"),
      createImportMapping: (b: Omit<M.ImportMapping, "id">) => post<M.ImportMapping>("/import-mappings", b),
      runImport: (eid: string, mappingId: string, documentId: string) => post<M.ImportResult>(`/engagements/${id(eid)}/imports`, { mapping_id: mappingId, document_id: documentId }),
      exportTransactions: (eid: string, fmt: "csv" | "xlsx") => download(`/engagements/${id(eid)}/exports/transactions.${fmt}`),
      tallyImport: (eid: string, b: Record<string, unknown> = {}) => post<M.ImportResult>(`/engagements/${id(eid)}/tally/import`, b),
      tallyExport: (eid: string) => download(`/engagements/${id(eid)}/tally/export.xml`),
      zohoConnectUrl: () => url("/integrations/zoho/connect"),
      zohoSync: (eid: string) => post<M.ImportResult>(`/engagements/${id(eid)}/zoho/sync`),
      inboxAddress: (eid: string) => get<M.InboxAddress>(`/engagements/${id(eid)}/inbox-address`),
      driveImport: (b: Record<string, unknown>) => post<M.ImportResult>("/integrations/drive/import", b),
      outlookImport: (b: Record<string, unknown>) => post<M.ImportResult>("/integrations/outlook/import", b),
      apiClients: () => get<M.ApiClient[]>("/api-clients"),
      createApiClient: (b: { name: string; scopes: string[] }) => post<M.ApiClient>("/api-clients", b),
      deleteApiClient: (cid: string) => del<unknown>(`/api-clients/${id(cid)}`),
      webhooks: () => get<M.Webhook[]>("/webhooks"),
      createWebhook: (b: { url: string; events: string[] }) => post<M.Webhook>("/webhooks", b),
      deleteWebhook: (wid: string) => del<unknown>(`/webhooks/${id(wid)}`),
      webhookDeliveries: (wid: string) => get<M.WebhookDelivery[]>(`/webhooks/${id(wid)}/deliveries`),
      itrJson: (eid: string) => download(`/engagements/${id(eid)}/exports/itr.json`),
      taxSoftware: (eid: string, format: string) => download(`/engagements/${id(eid)}/exports/tax-software`, { format }),
    },
  };
}

export type TaxAiApi = ReturnType<typeof createApiClient>;
