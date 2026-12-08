/**
 * Small fetch-based client for the TaxAI API (v1). Paths and payloads follow docs/openapi.json.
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

function itemText(d: unknown): string {
  if (typeof d === "string") return d;
  if (d && typeof d === "object") {
    const o = d as Record<string, unknown>;
    if (typeof o.msg === "string") {
      const loc = Array.isArray(o.loc) ? o.loc.filter((x) => x !== "body").join(".") : "";
      return loc ? `${loc}: ${o.msg}` : o.msg;
    }
    if (typeof o.message === "string") return typeof o.path === "string" ? `${o.path}: ${o.message}` : o.message;
  }
  return JSON.stringify(d);
}

/**
 * Normalised API error. `detail` is FastAPI's `detail`; `body` is the whole JSON body.
 * `reasons` lists blocking reasons (409 export gate: `{detail, reasons: [...]}`), validation errors
 * (`{detail, validation: {errors}}`) or a 422 validation list.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly body: unknown;
  readonly reasons: string[];
  constructor(status: number, detail: unknown, body?: unknown) {
    super(ApiError.messageOf(status, detail));
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.body = body ?? detail;
    this.reasons = ApiError.reasonsOf(detail, body);
  }
  get isAuth() { return this.status === 401; }
  /** 401 whose detail says the session still needs MFA ("mfa required"). */
  get needsMfa() { return this.status === 401 && /mfa/i.test(String(typeof this.detail === "string" ? this.detail : "")); }
  get isForbidden() { return this.status === 403; }
  get isPaymentRequired() { return this.status === 402; }
  get isConflict() { return this.status === 409; }

  static messageOf(status: number, detail: unknown): string {
    if (typeof detail === "string" && detail) return detail;
    if (Array.isArray(detail)) return detail.map(itemText).join("; ");
    if (detail && typeof detail === "object") {
      const o = detail as Record<string, unknown>;
      if (typeof o.message === "string") return o.message;
      if (typeof o.detail === "string") return o.detail;
    }
    return `Request failed (${status})`;
  }
  static reasonsOf(detail: unknown, body?: unknown): string[] {
    const b = body && typeof body === "object" && !Array.isArray(body) ? (body as Record<string, unknown>) : null;
    if (b && Array.isArray(b.reasons)) return b.reasons.map(itemText);
    const v = b?.validation as { errors?: unknown[] } | undefined;
    if (v && Array.isArray(v.errors)) return v.errors.map(itemText);
    if (Array.isArray(detail)) return detail.map(itemText);
    if (detail && typeof detail === "object" && Array.isArray((detail as Record<string, unknown>).reasons)) {
      return ((detail as Record<string, unknown>).reasons as unknown[]).map(itemText);
    }
    return [];
  }
}

type Query = Record<string, string | number | boolean | null | undefined>;
interface ReqOpts { query?: Query; body?: unknown; form?: FormData; bytes?: Blob; signal?: AbortSignal; headers?: Record<string, string> }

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

function errorFrom(status: number, parsed: unknown): ApiError {
  const b = parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : null;
  return new ApiError(status, b && "detail" in b ? b.detail : parsed, parsed);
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
    let parsed: unknown = res.statusText || null;
    try { parsed = await res.json(); } catch { /* not JSON */ }
    const err = errorFrom(res.status, parsed);
    opts.onError?.(err);
    throw err;
  }

  async function raw(method: string, path: string, o: ReqOpts = {}): Promise<Response> {
    const h = await headers(o.headers);
    let body: BodyInit | undefined;
    if (o.form) body = o.form;
    else if (o.bytes) {
      h["Content-Type"] = "application/octet-stream";
      body = o.bytes;
    } else if (o.body !== undefined) {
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

  /** POST a multipart form with progress (XHR when available so progress events work in browsers and React Native). */
  async function postForm<T>(path: string, form: FormData, o: { onProgress?: (f: number) => void; signal?: AbortSignal } = {}): Promise<T> {
    if (typeof XMLHttpRequest === "undefined") return req<T>("POST", path, { form, signal: o.signal });
    const h = await headers();
    return new Promise<T>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", url(path));
      xhr.withCredentials = opts.auth === "cookie";
      for (const [k, v] of Object.entries(h)) xhr.setRequestHeader(k, v);
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) o.onProgress?.(e.loaded / e.total); };
      xhr.onload = () => {
        let parsed: unknown = null;
        try { parsed = JSON.parse(xhr.responseText); } catch { parsed = xhr.responseText; }
        if (xhr.status >= 200 && xhr.status < 300) { o.onProgress?.(1); resolve(parsed as T); return; }
        const err = errorFrom(xhr.status, parsed);
        opts.onError?.(err);
        reject(err);
      };
      xhr.onerror = () => { const err = new ApiError(0, "Network error during upload"); opts.onError?.(err); reject(err); };
      xhr.onabort = () => reject(Object.assign(new Error("Upload cancelled"), { name: "AbortError" }));
      o.signal?.addEventListener("abort", () => xhr.abort());
      xhr.send(form);
    });
  }

  /** Upload one file to an engagement (multipart field `files`; `source` and `entity_id` are form fields). */
  function uploadOne(engagementId: string, file: UploadFile, name: string, o: UploadOptions = {}): Promise<M.UploadOut> {
    const form = new FormData();
    form.append("files", file as Blob, name);
    form.append("source", o.source ?? "upload");
    if (o.entityId) form.append("entity_id", o.entityId);
    return postForm<M.UploadOut>(`/engagements/${id(engagementId)}/documents`, form, o);
  }

  /**
   * Resumable upload (browser File/Blob only): sends the file in chunks; after a dropped connection call again with
   * `resumeId` (reported through `onSession`) to continue from the bytes the server already has.
   */
  async function uploadResumable(engagementId: string, file: Blob, name: string,
    o: UploadOptions & { resumeId?: string | null; onSession?: (uploadId: string) => void } = {}): Promise<M.UploadResult> {
    let s = o.resumeId ? await get<M.UploadSession>(`/uploads/${id(o.resumeId)}`) : null;
    if (!s || s.status === "aborted") {
      s = await post<M.UploadSession>(`/engagements/${id(engagementId)}/uploads`,
        { filename: name, size_bytes: file.size, source: o.source ?? "upload", entity_id: o.entityId ?? null });
    }
    o.onSession?.(s.id);
    let received = s.received;
    while (s.status === "open" && received < file.size) {
      o.onProgress?.(received / file.size);
      try {
        s = await req<M.UploadSession>("PUT", `/uploads/${id(s.id)}/chunk`,
          { query: { offset: received }, bytes: file.slice(received, received + s.chunk_size), signal: o.signal });
        received = s.received;
      } catch (e) {
        const at = e instanceof ApiError && e.status === 409 ? (e.detail as { received?: number } | null)?.received : undefined;
        if (typeof at !== "number") throw e;
        received = at;  // the server already had this chunk: continue from its offset
      }
    }
    const out = await post<M.UploadResult>(`/uploads/${id(s.id)}/complete`);
    o.onProgress?.(1);
    return out;
  }

  return {
    url, req, raw, download, get, post, patch, put, del, postForm,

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
      /** Upload trust gate: a firm user confirms the firm may process this client's documents. */
      dataConsent: (clientId: string) => get<M.ClientDataConsent>(`/clients/${id(clientId)}/data-consent`),
      setDataConsent: (clientId: string, accept: boolean, statementVersion?: string) =>
        post<M.ClientDataConsent>(`/clients/${id(clientId)}/data-consent`, { accept, statement_version: statementVersion }),
      /** DPDP erasure: requires the exact client name as confirmation. */
      erase: (clientId: string, b: { confirm_client_name: string; reason: string }) => post<Record<string, unknown>>(`/privacy/clients/${id(clientId)}/erase`, b),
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
      setFlag: (key: string, enabled: boolean) => put<M.FeatureFlags>(`/firm/flags/${id(key)}`, undefined, { enabled }),
      audit: (q: { entity_type?: string; entity_id?: string; limit?: number } = {}) => get<M.AuditEvent[]>("/audit", q),
      branding: () => get<M.Branding>("/firm/branding"),
      setBranding: (b: M.BrandingIn) => put<M.Branding>("/firm/branding", b),
      verifyDomain: () => post<M.DomainVerifyOut>("/firm/branding/domain/verify"),
      publicBranding: (domain: string) => get<Pick<M.Branding, "display_name" | "logo_url" | "primary_color" | "accent_color">>("/public/branding", { domain }),
      retention: () => get<M.RetentionPolicy>("/retention/policy"),
    },

    documents: {
      list: (eid: string) => get<M.Document[]>(`/engagements/${id(eid)}/documents`),
      upload: uploadOne,
      uploadResumable,
      abortUpload: (uploadId: string) => del<M.UploadSession>(`/uploads/${id(uploadId)}`),
      get: (did: string) => get<M.Document>(`/documents/${id(did)}`),
      file: (did: string) => download(`/documents/${id(did)}/file`),
      pages: (did: string) => get<M.PageInfo[]>(`/documents/${id(did)}/pages`),
      page: (did: string, n: number) => get<M.PageDetail>(`/documents/${id(did)}/pages/${n}`),
      pageImageUrl: (did: string, n: number) => url(`/documents/${id(did)}/pages/${n}/image`),
      pageImage: (did: string, n: number) => download(`/documents/${id(did)}/pages/${n}/image`),
      retry: (did: string) => post<M.Document>(`/documents/${id(did)}/retry`),
      update: (did: string, b: M.DocPatch) => patch<M.Document>(`/documents/${id(did)}`, b),
      resolveDuplicate: (did: string, action: M.DuplicateAction) => post<M.Document>(`/documents/${id(did)}/resolve-duplicate`, { action }),
      fields: (did: string) => get<M.ExtractedField[]>(`/documents/${id(did)}/fields`),
      anomalies: (did: string) => get<M.AnomalyReport>(`/documents/${id(did)}/anomalies`),
      insight: (did: string) => get<M.DocInsight>(`/documents/${id(did)}/insight`),
      summary: (eid: string) => get<M.DocumentSummary>(`/engagements/${id(eid)}/document-summary`),
    },

    review: {
      queue: (eid: string) => get<M.ReviewQueueItem[]>(`/engagements/${id(eid)}/review-queue`),
      updateField: (fid: string, b: M.FieldPatch) => patch<M.ExtractedField>(`/fields/${id(fid)}`, b),
      evidence: (refType: M.EvidenceRefType, refId: string) => get<M.Evidence>(`/evidence/${refType}/${id(refId)}`),
      /** `previewUrl` is Evidence.preview_url, or built from a document id and snippet location. */
      sourcePreview: (previewUrl: string) => get<M.SourcePreview>(previewUrl),
      evalsLatest: (pack?: string) => get<M.EvalRun>("/evals/latest", { pack }),
      evalsRun: (pack = "builtin") => post<M.EvalRun>("/evals/run", { pack }),
    },

    recon: {
      transactions: (eid: string, q: { source_kind?: M.SourceKind; include_superseded?: boolean; limit?: number; offset?: number } = {}) =>
        get<M.Transaction[]>(`/engagements/${id(eid)}/transactions`, q),
      updateTransaction: (tid: string, b: M.TransactionPatch) => patch<M.Transaction>(`/transactions/${id(tid)}`, b),
      /** 409 (detail.missing) when the kind is not ready; check `available` first. */
      run: (eid: string, kind: M.ReconKind) => post<M.ReconRun>(`/engagements/${id(eid)}/reconciliations`, { kind }),
      available: (eid: string) => get<M.ReconAvailability[]>(`/engagements/${id(eid)}/reconciliations/available`),
      runs: (eid: string, kind?: M.ReconKind) => get<M.ReconRun[]>(`/engagements/${id(eid)}/reconciliations`, { kind }),
      getRun: (rid: string) => get<M.ReconRun>(`/reconciliations/${id(rid)}`),
      matches: (rid: string) => get<M.Match[]>(`/reconciliations/${id(rid)}/matches`),
      exceptions: (eid: string, q: { status?: string; kind?: string; recon_kind?: string; severity?: string; assignee_id?: string; overdue?: boolean; include_obsolete?: boolean } = {}) =>
        get<M.ReconException[]>(`/engagements/${id(eid)}/exceptions`, q),
      getException: (xid: string) => get<M.ReconException>(`/exceptions/${id(xid)}`),
      resolve: (xid: string, b: M.ResolveIn) => post<M.ReconException>(`/exceptions/${id(xid)}/resolve`, b),
      waive: (xid: string, reason: string) => post<M.ReconException>(`/exceptions/${id(xid)}/waive`, { reason }),
      reopen: (xid: string) => post<M.ReconException>(`/exceptions/${id(xid)}/reopen`, {}),
      updateException: (xid: string, b: M.ExceptionPatch) => patch<M.ReconException>(`/exceptions/${id(xid)}`, b),
      dispositions: () => get<M.Disposition[]>("/exception-dispositions"),
      explain: (xid: string) => post<M.AIExplanation>(`/exceptions/${id(xid)}/explain`),
      approveExplanation: (xid: string) => post<M.AIExplanation>(`/exceptions/${id(xid)}/explanation/approve`),
      rulePacks: () => get<M.RulePack[]>("/rule-packs"),
      rulePack: (code: string, version?: string) => get<M.RulePack>(`/rule-packs/${id(code)}`, { version }),
    },

    workpapers: {
      templates: () => get<M.Template[]>("/templates"),
      /** Templates for one engagement: whether each suits its type and whether its documents can fill it. */
      engagementTemplates: (eid: string) => get<M.EngagementTemplate[]>(`/engagements/${id(eid)}/workpaper-templates`),
      template: (code: string, version?: string) => get<M.Template>(`/templates/${id(code)}`, { version }),
      generate: (eid: string, templateCode: string, version?: string) => post<M.Workpaper>(`/engagements/${id(eid)}/workpapers`, { template_code: templateCode, version }),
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
      schedule: (eid: string, code: string) => get<M.Schedule>(`/engagements/${id(eid)}/schedules/${id(code)}`),
      rollForward: (eid: string, fromEngagementId: string) => post<M.RollForwardOut>(`/engagements/${id(eid)}/roll-forward`, { from_engagement_id: fromEngagementId }),
      rollForwardState: (eid: string) => get<M.RollForwardState>(`/engagements/${id(eid)}/roll-forward`),
      verifyRollItem: (itemId: string) => post<M.RollForwardItem>(`/roll-forward/${id(itemId)}/verify`),
      notes: (eid: string) => get<M.WorkpaperNote[]>(`/engagements/${id(eid)}/workpaper-notes`),
      addNote: (eid: string, b: { title: string; body: string }) => post<M.WorkpaperNote>(`/engagements/${id(eid)}/workpaper-notes`, b),
      verifyNote: (noteId: string) => post<M.WorkpaperNote>(`/workpaper-notes/${id(noteId)}/verify`),
      /** Builds a consolidation workpaper across the client's entities. */
      consolidation: (eid: string, b: M.ConsolidationIn = {}) => post<M.Workpaper>(`/engagements/${id(eid)}/consolidation`, b),
      compose: (description: string, engagementId?: string) => post<M.ComposeOut>("/templates/compose", { description, engagement_id: engagementId }),
      marketplace: () => get<M.MarketplaceTemplate[]>("/marketplace/templates"),
      submitToMarketplace: (b: M.MarketplaceSubmitIn) => post<M.MarketplaceTemplate>("/marketplace/templates", b),
      reviewMarketplace: (tid: string, decision: "approve" | "reject", notes?: string) => post<M.MarketplaceTemplate>(`/marketplace/templates/${id(tid)}/review`, { decision, notes }),
    },

    ai: {
      ask: (eid: string, question: string) => post<M.AskOut>(`/engagements/${id(eid)}/ask`, { question }),
      evidenceSuggestions: (eid: string) => get<M.EvidenceSuggestion[]>(`/engagements/${id(eid)}/evidence-suggestions`),
      reviewMemo: (eid: string) => post<M.ReviewMemo>(`/engagements/${id(eid)}/review-memo`),
      reviewMemos: (eid: string) => get<M.ReviewMemo[]>(`/engagements/${id(eid)}/review-memos`),
      checklistAdvice: (eid: string) => get<M.ChecklistAdvice>(`/engagements/${id(eid)}/checklist-advice`),
      outreachDraft: (eid: string, b: M.OutreachIn = {}) => post<M.OutreachOut>(`/engagements/${id(eid)}/outreach-draft`, b),
      codingSuggestions: (eid: string, txnIds?: string[]) => post<M.CodingSuggestion[]>(`/engagements/${id(eid)}/coding-suggestions`, txnIds ? { txn_ids: txnIds } : {}),
      listCodingSuggestions: (eid: string, status?: string) => get<M.CodingSuggestion[]>(`/engagements/${id(eid)}/coding-suggestions`, { status }),
      applyCoding: (b: M.CodingApplyIn) => post<M.CodingApplyOut>("/coding-suggestions/apply", b),
      research: (question: string, taxYear?: string) => post<M.ResearchOut>("/research/ask", { question, tax_year: taxYear || undefined }),
      researchSources: (taxYear?: string) => get<M.ResearchSource[]>("/research/sources", { tax_year: taxYear }),
      scenarios: (eid: string, assumptions: M.ScenarioAssumptions) => post<M.ScenarioOut>(`/engagements/${id(eid)}/scenarios`, { assumptions }),
      taxRates: () => get<M.TaxRates>("/taxcalc/rates"),
      settings: () => get<M.AISettings>("/ai/settings"),
      updateSettings: (b: M.AISettingsIn) => put<M.AISettings>("/ai/settings", b),
      routes: () => get<M.AIRoutes>("/ai/routes"),
      setRoutes: (b: M.AIRoutesIn) => put<M.AIRoutes>("/ai/routes", b),
      usage: (days?: number) => get<M.AIUsage>("/ai/usage", { days }),
    },

    platform: {
      checklist: (eid: string) => get<M.ChecklistItem[]>(`/engagements/${id(eid)}/checklist`),
      checklistSummary: (eid: string) => get<M.ChecklistSummary>(`/engagements/${id(eid)}/checklist/summary`),
      seedChecklist: (eid: string) => post<M.ChecklistItem[]>(`/engagements/${id(eid)}/checklist/seed`),
      addChecklistItem: (eid: string, b: M.ChecklistItemIn) => post<M.ChecklistItem>(`/engagements/${id(eid)}/checklist`, b),
      updateChecklistItem: (cid: string, b: M.ChecklistItemPatch) => patch<M.ChecklistItem>(`/checklist/${id(cid)}`, b),
      tasks: (eid: string, q: { mine?: boolean; overdue?: boolean; status?: string } = {}) => get<M.Task[]>(`/engagements/${id(eid)}/tasks`, q),
      createTask: (eid: string, b: M.TaskIn) => post<M.Task>(`/engagements/${id(eid)}/tasks`, b),
      updateTask: (tid: string, b: M.TaskPatch) => patch<M.Task>(`/tasks/${id(tid)}`, b),
      myTasks: (q: { mine?: boolean; overdue?: boolean; status?: string; engagement_id?: string } = {}) => get<M.Task[]>("/tasks", q),
      overdue: (mine?: boolean) => get<M.OverdueOut>("/tasks/overdue", { mine }),
      comments: (q: { ref_type?: string; ref_id?: string; engagement_id?: string; document_id?: string; page_no?: number }) => get<M.Comment[]>("/comments", q),
      addComment: (b: M.CommentIn) => post<M.Comment>("/comments", b),
      notifications: (unread?: boolean) => get<M.Notification[]>("/notifications", { unread }),
      markNotificationRead: (nid: string) => post<{ ok: true }>(`/notifications/${id(nid)}/read`),
      portalRequests: (q: { engagement_id?: string; status?: string } = {}) => get<M.PortalRequest[]>("/portal/requests", q),
      portalRequest: (rid: string) => get<M.PortalRequest>(`/portal/requests/${id(rid)}`),
      createPortalRequest: (b: M.PortalRequestIn) => post<M.PortalRequest>("/portal/requests", b),
      closePortalRequest: (rid: string) => post<M.PortalRequest>(`/portal/requests/${id(rid)}/close`),
      portalUpload: (rid: string, files: { file: UploadFile; name: string }[], checklistItemId?: string, o: { onProgress?: (f: number) => void } = {}) => {
        const form = new FormData();
        for (const f of files) form.append("files", f.file as Blob, f.name);
        if (checklistItemId) form.append("checklist_item_id", checklistItemId);
        return postForm<M.PortalUploadOut>(`/portal/requests/${id(rid)}/upload`, form, o);
      },
      portalDocuments: () => get<M.PortalDocument[]>("/portal/documents"),
      outbox: (q: { status?: string; engagement_id?: string } = {}) => get<M.OutboxMessage[]>("/outbox", q),
      createOutbox: (b: M.OutboxIn) => post<M.OutboxMessage>("/outbox", b),
      updateOutbox: (oid: string, b: M.OutboxPatch) => patch<M.OutboxMessage>(`/outbox/${id(oid)}`, b),
      discardOutbox: (oid: string) => del<unknown>(`/outbox/${id(oid)}`),
      approveOutbox: (oid: string) => post<M.OutboxMessage>(`/outbox/${id(oid)}/approve`),
      sendOutbox: (oid: string) => post<M.OutboxMessage>(`/outbox/${id(oid)}/send`),
      shareLinks: (engagementId?: string) => get<M.ShareLink[]>("/share-links", { engagement_id: engagementId }),
      createShareLink: (b: M.ShareLinkIn) => post<M.ShareLink>("/share-links", b),
      revokeShareLink: (sid: string) => del<unknown>(`/share-links/${id(sid)}`),
      publicShare: (token: string) => get<M.PublicShare>(`/public/share/${id(token)}`),
      billingPlans: () => get<M.BillingPlans>("/billing/plans"),
      billingPlan: () => get<M.BillingPlan>("/billing/plan"),
      billingUsage: (month?: string) => get<M.BillingUsage>("/billing/usage", { month }),
      billingEvents: (month?: string, limit?: number) => get<M.UsageEvent[]>("/billing/usage/events", { month, limit }),
      checkout: (b: M.CheckoutIn) => post<M.CheckoutOut>("/billing/checkout", b),
      demoStart: (b: M.DemoStartIn = {}) => post<M.DemoStartOut>("/demo/start", b),
      demoRunSample: (eid: string) => post<M.DemoRunOut>(`/demo/${id(eid)}/run-sample`),
      demoState: (eid: string) => get<M.DemoState>(`/demo/${id(eid)}`),
      demoDownload: (eid: string) => download(`/demo/${id(eid)}/download`),
      sampleWorkbook: () => download("/public/sample-workbook"),
      publicChecklist: (type: string, fy: string, clientType?: string) => get<M.PublicChecklist>("/public/tools/checklist", { type, fy, client_type: clientType }),
      publicBankRec: (files: { bank: Blob; ledger: Blob; bankName?: string; ledgerName?: string } | "sample") => {
        if (files === "sample") return req<M.PublicBankRecResult>("POST", "/public/tools/bank-reconciliation", { query: { sample: true } });
        const form = new FormData();
        form.append("bank", files.bank, files.bankName ?? "bank.csv");
        form.append("ledger", files.ledger, files.ledgerName ?? "ledger.csv");
        return req<M.PublicBankRecResult>("POST", "/public/tools/bank-reconciliation", { form });
      },
      track: (b: M.AnalyticsEventIn) => post<{ accepted: boolean; dropped_props?: string[] }>("/analytics/events", b),
      analyticsConsent: () => get<{ opt_out: boolean }>("/analytics/consent"),
      setAnalyticsConsent: (optOut: boolean) => put<{ opt_out: boolean }>("/analytics/consent", { opt_out: optOut }),
      funnel: (days?: number) => get<M.Funnel>("/analytics/funnel", { days }),
      kpis: (days?: number) => get<M.Kpis>("/kpis", { days }),
      referrals: () => get<M.Referral[]>("/referrals"),
      createReferral: (b: { kind?: string; label?: string | null } = {}) => post<M.Referral>("/referrals", b),
      referral: (code: string, anonId?: string) => get<M.ReferralLanding>(`/referrals/${id(code)}`, { anon_id: anonId }),
      redeemReferral: (code: string) => post<Record<string, unknown>>(`/referrals/${id(code)}/redeem`),
      registerDevice: (b: M.DeviceIn) => post<M.Device>("/devices", b),
      devices: () => get<M.Device[]>("/devices"),
      removeDevice: (did: string) => del<unknown>(`/devices/${id(did)}`),
    },

    integ: {
      importMappings: () => get<M.ImportMapping[]>("/import-mappings"),
      createImportMapping: (b: M.ImportMappingIn) => post<M.ImportMapping>("/import-mappings", b),
      runImport: (eid: string, mappingId: string, documentId: string) => post<M.ImportRun>(`/engagements/${id(eid)}/imports`, { mapping_id: mappingId, document_id: documentId }),
      imports: (eid: string) => get<M.ImportRun[]>(`/engagements/${id(eid)}/imports`),
      exportTransactions: (eid: string, fmt: "csv" | "xlsx") => download(`/engagements/${id(eid)}/exports/transactions.${fmt}`),
      exportExceptions: (eid: string, fmt: "csv" | "xlsx") => download(`/engagements/${id(eid)}/exports/exceptions.${fmt}`),
      exportRuns: (eid: string) => get<M.ExportRun[]>(`/engagements/${id(eid)}/exports`),
      itrJson: (eid: string, form = "ITR1") => get<M.ItrExport>(`/engagements/${id(eid)}/exports/itr.json`, { form }),
      taxSoftware: (eid: string, format?: string) => download(`/engagements/${id(eid)}/exports/tax-software`, { format }),
      tallyFormats: () => get<{ import: string[]; export: string[]; validation: string }>("/integrations/tally/formats"),
      /** Import a Tally XML export (file upload) or an already uploaded document. */
      tallyImport: (eid: string, src: { file: UploadFile; name: string } | { documentId: string }) => {
        const form = new FormData();
        if ("documentId" in src) form.append("document_id", src.documentId);
        else form.append("file", src.file as Blob, src.name);
        return postForm<M.TallyImportOut>(`/engagements/${id(eid)}/tally/import`, form);
      },
      tallyLedgers: (eid: string) => get<M.TallyLedger[]>(`/engagements/${id(eid)}/tally/ledgers`),
      tallyMappingExceptions: (eid: string) => get<M.TallyMappingExceptions>(`/engagements/${id(eid)}/tally/mapping-exceptions`),
      tallyLedgerMap: (eid: string, items: { account_code: string; tally_ledger: string }[]) => put<unknown>(`/engagements/${id(eid)}/tally/ledger-map`, { items }),
      tallyExport: (eid: string, bankLedger?: string) => download(`/engagements/${id(eid)}/tally/export.xml`, { bank_ledger: bankLedger }),
      tallyExportReport: (eid: string, bankLedger?: string) => get<M.TallyExportReport>(`/engagements/${id(eid)}/tally/export-report`, { bank_ledger: bankLedger }),
      zohoStatus: () => get<M.ZohoStatus>("/integrations/zoho"),
      zohoDisconnect: () => del<unknown>("/integrations/zoho"),
      /** Starts the Zoho OAuth flow: navigate the browser to `authorize_url` (admin only). */
      zohoConnect: () => get<{ authorize_url: string; scopes: string[]; data_centre: string }>("/integrations/zoho/connect"),
      zohoSync: (eid: string, b: { organization_id?: string | null; date_from?: string | null; date_to?: string | null; include?: string[] } = {}) =>
        post<M.ImportRun>(`/engagements/${id(eid)}/zoho/sync`, b),
      zohoSyncs: (eid: string) => get<M.ImportRun[]>(`/engagements/${id(eid)}/zoho/syncs`),
      inboxAddress: (eid: string) => get<M.InboxAddress>(`/engagements/${id(eid)}/inbox-address`),
      rotateInboxAddress: (eid: string) => post<M.InboxAddress>(`/engagements/${id(eid)}/inbox-address/rotate`),
      inboundItems: (eid: string) => get<M.InboundItem[]>(`/engagements/${id(eid)}/inbound-items`),
      heldItems: () => get<M.InboundItem[]>("/inbound/held"),
      assignInbound: (itemId: string, engagementId: string, reason: string) => post<M.InboundItem>(`/inbound/items/${id(itemId)}/assign`, { engagement_id: engagementId, reason }),
      discardInbound: (itemId: string, reason: string) => post<M.InboundItem>(`/inbound/items/${id(itemId)}/discard`, { reason }),
      consents: () => get<M.IntegrationConsent[]>("/integrations/consents"),
      grantConsent: (b: M.ConsentIn) => post<M.IntegrationConsent>("/integrations/consents", b),
      revokeConsent: (cid: string) => del<unknown>(`/integrations/consents/${id(cid)}`),
      driveImport: (b: { engagement_id: string; file_ids: string[]; access_token: string }) => post<M.CloudImportOut>("/integrations/drive/import", b),
      outlookImport: (b: { engagement_id: string; message_id: string; access_token: string; attachment_ids?: string[] | null }) => post<M.CloudImportOut>("/integrations/outlook/import", b),
      apiClients: () => get<M.ApiClient[]>("/api-clients"),
      createApiClient: (b: M.ApiClientIn) => post<M.ApiClient>("/api-clients", b),
      deleteApiClient: (cid: string) => del<unknown>(`/api-clients/${id(cid)}`),
      webhooks: () => get<M.Webhook[]>("/webhooks"),
      createWebhook: (b: M.WebhookIn) => post<M.Webhook>("/webhooks", b),
      deleteWebhook: (wid: string) => del<unknown>(`/webhooks/${id(wid)}`),
      testWebhook: (wid: string) => post<M.WebhookDelivery>(`/webhooks/${id(wid)}/test`),
      webhookDeliveries: (wid: string, limit?: number) => get<M.WebhookDelivery[]>(`/webhooks/${id(wid)}/deliveries`, { limit }),
      redeliver: (deliveryId: string) => post<M.WebhookDelivery>(`/webhooks/deliveries/${id(deliveryId)}/redeliver`),
    },
  };
}

export type TaxAiApi = ReturnType<typeof createApiClient>;
