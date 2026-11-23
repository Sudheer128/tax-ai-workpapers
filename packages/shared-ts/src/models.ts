/**
 * Typed models for every resource in docs/API_CONTRACT.md (v1).
 * Conventions: ids are UUID strings, dates are ISO strings, money is integer paise (`*_paise`).
 *
 * CORE shapes (auth, tenancy, documents) mirror the implemented FastAPI code exactly.
 * Shapes for modules still being built are taken from the contract text and the core SQLAlchemy
 * models; fields the contract does not pin down are optional and marked "assumed".
 */

export type UUID = string;
export type ISODate = string; // "2026-03-31"
export type ISODateTime = string; // "2026-03-31T10:00:00+00:00"
export type Paise = number; // integer paise; never a float

// ───────────────────────────── Auth & tenancy (CORE, implemented) ─────────────────────────────

export type Role = "firm_admin" | "preparer" | "reviewer" | "client";
export const ROLES: Role[] = ["firm_admin", "preparer", "reviewer", "client"];

/** Mirrors taxai.deps.ROLE_PERMS so the UI can hide actions a role cannot perform. */
export type Permission = "read" | "write" | "review" | "approve" | "admin" | "client_portal";
export const ROLE_PERMS: Record<Role, Permission[]> = {
  firm_admin: ["read", "write", "review", "approve", "admin", "client_portal"],
  preparer: ["read", "write"],
  reviewer: ["read", "write", "review", "approve"],
  client: ["client_portal"],
};
export function can(role: Role | string | null | undefined, perm: Permission): boolean {
  return !!role && (ROLE_PERMS[role as Role] ?? []).includes(perm);
}

export interface SignupIn { firm_name: string; name: string; email: string; password: string }
export interface SignupOut { token: string; mfa_passed: boolean; firm_id: UUID; mfa_enroll_required: true }
export interface LoginIn { email: string; password: string }
export interface LoginOut {
  token: string;
  mfa_passed: boolean;
  firm_id: UUID | null;
  mfa_required: boolean;
  mfa_enroll_required: boolean;
}
export interface MfaSetupOut { secret: string; otpauth_uri: string }
export interface AcceptInviteIn { token: string; name: string; password: string }
export interface AcceptInviteOut extends LoginOut {}
export interface InvitationIn { email: string; role: Role; client_id?: UUID | null }
export interface InvitationOut { invitation_id: UUID; token: string }

export interface FirmSettings {
  require_mfa?: boolean;
  four_eyes?: boolean;
  ai_enabled?: boolean;
  retention_days?: number;
  [k: string]: unknown;
}
export interface FirmTheme { logo_url?: string | null; primary_color?: string | null; custom_domain?: string | null; [k: string]: unknown }

export interface Me {
  user: { id: UUID; email: string; name: string; mfa_enabled: boolean };
  firm: { id: UUID; name: string; is_demo: boolean; settings: FirmSettings; theme: FirmTheme };
  role: Role;
  client_id: UUID | null;
  firms: { id: UUID; role: Role; name: string }[];
}

export interface Member { user_id: UUID; name: string; email: string; role: Role; client_id: UUID | null }
export interface SettingsPatch { four_eyes?: boolean; ai_enabled?: boolean; require_mfa?: boolean; retention_days?: number }
export type FeatureFlags = Record<string, boolean>;

export interface AuditEvent {
  id: number;
  actor_id: UUID | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  meta: Record<string, unknown>;
  at: ISODateTime;
}

export type ClientType = "individual" | "huf" | "firm" | "company" | "llp" | "trust" | string;
export interface Client { id: UUID; name: string; pan: string | null; client_type: ClientType }
export interface ClientIn { name: string; pan?: string | null; client_type: ClientType }

export interface Entity {
  id: UUID; name: string; kind: "primary" | "branch" | "subsidiary" | string;
  parent_id: UUID | null; pan: string | null; gstin: string | null; tan: string | null;
}
export interface EntityIn { name: string; kind?: string; parent_id?: UUID | null; pan?: string | null; gstin?: string | null; tan?: string | null }

export type EngagementType = "income_tax" | "gst" | "tds" | "audit" | string;
export type TaxLaw = "ITA1961" | "ITA2025";
export interface Engagement {
  id: UUID; client_id: UUID; name: string; financial_year: string; engagement_type: EngagementType;
  jurisdiction: string; tax_law: TaxLaw; status: string; prior_engagement_id: UUID | null; created_at: ISODateTime;
}
export interface EngagementIn { client_id: UUID; name: string; financial_year: string; engagement_type: EngagementType; prior_engagement_id?: UUID | null }

/** Mirrors taxai.tenancy.service.tax_law_for: Income-tax Act 2025 applies from tax year 2026-27. */
export function taxLawFor(fy: string): TaxLaw | null {
  const m = /^(\d{4})-(\d{2})$/.exec(fy);
  if (!m || (Number(m[1]) + 1) % 100 !== Number(m[2])) return null;
  return Number(m[1]) >= 2026 ? "ITA2025" : "ITA1961";
}
export const TAX_LAW_LABEL: Record<TaxLaw, string> = {
  ITA1961: "Income-tax Act, 1961 (financial year / assessment year)",
  ITA2025: "Income-tax Act, 2025 (\"tax year\"; e.g. Form 26AS → Form 168)",
};

// ───────────────────────────── Documents (CORE, implemented) ─────────────────────────────

export type DocStatus = "uploaded" | "processing" | "ready" | "needs_review" | "rejected" | "failed" | "duplicate";
export type DocType =
  | "bank_statement" | "ledger" | "form16" | "ais" | "tis" | "form26as" | "gstr2b" | "purchase_register"
  | "sales_register" | "invoice" | "salary_slip" | "capital_gains" | "rent_receipt" | "investment_proof" | "other";
export const DOC_TYPES: DocType[] = [
  "bank_statement", "ledger", "form16", "ais", "tis", "form26as", "gstr2b", "purchase_register",
  "sales_register", "invoice", "salary_slip", "capital_gains", "rent_receipt", "investment_proof", "other",
];
export type DocSource = "upload" | "portal" | "mobile" | "share" | "email" | "drive" | "outlook" | "demo";

export interface Document {
  id: UUID; engagement_id: UUID; entity_id: UUID | null;
  original_filename: string; generated_name: string | null; mime: string; size_bytes: number;
  source: DocSource; status: DocStatus; error: string | null;
  doc_type: DocType | "unknown" | null; doc_type_confidence: number | null; page_count: number | null;
  duplicate_of: UUID | null; version_of: UUID | null; language: string | null;
  quality_flags: string[]; sha256: string; created_at: ISODateTime;
  /** Only on GET /documents/{id}. */
  field_count?: number;
  needs_review_count?: number;
}
export interface UploadResult { filename: string; ok: boolean; document?: Document; error?: string }
export interface UploadOut { results: UploadResult[] }
export interface DocPatch { generated_name?: string | null; doc_type?: DocType | null; entity_id?: UUID | null }
export type DuplicateAction = "keep_both" | "discard" | "supersede";
export interface PageInfo { page_no: number; width: number; height: number; ocr: boolean }
export interface PageDetail extends PageInfo { text: string; words: [number, number, number, number, string][] }

// ───────────────────────────── DOCAI-B ─────────────────────────────

export type BBox = [number, number, number, number]; // PDF points, origin top-left
export type FieldStatus = "auto" | "needs_review" | "confirmed" | "corrected" | "rejected" | string;
export interface ExtractedField {
  id: UUID; field_key: string; data_type: "money" | "date" | "text" | "id" | string;
  value_text: string | null; value_paise: Paise | null; value_date: ISODate | null;
  confidence: number; critical: boolean; page_no: number | null; bbox: BBox | null; snippet: string | null;
  extractor: string; parser_version: string; status: FieldStatus;
  document_id?: UUID;
}
export interface ReviewQueueItem extends ExtractedField { document: { id: UUID; original_filename: string } }
export type FieldAction = "confirm" | "correct" | "reject";
export interface FieldPatch { action: FieldAction; value_text?: string | null; value_paise?: Paise | null; value_date?: ISODate | null; reason?: string }

export type EvidenceRefType = "field" | "transaction";
export interface Evidence {
  document_id: UUID; document_name: string; page_no: number | null; bbox: BBox | null; snippet: string | null;
  page_width: number | null; page_height: number | null; image_url: string | null;
}
/** Summary counts; exact keys are owned by DOCAI-B (assumed). */
export interface DocumentSummary {
  by_type?: Record<string, number>;
  by_status?: Record<string, number>;
  quality_flags?: Record<string, number> | string[];
  duplicates?: number;
  versions?: number;
  [k: string]: unknown;
}
export interface Anomaly { code?: string; message: string; severity?: string; page_no?: number | null; bbox?: BBox | null; informational?: boolean; [k: string]: unknown }
export interface EvalResult { [k: string]: unknown }

// ───────────────────────────── RECON ─────────────────────────────

export type SourceKind = "bank" | "ledger" | "ais" | "tis" | "26as" | "form16" | "gstr2b" | "purchase" | "sales" | "invoice";
export const SOURCE_KINDS: SourceKind[] = ["bank", "ledger", "ais", "tis", "26as", "form16", "gstr2b", "purchase", "sales", "invoice"];
export interface Transaction {
  id: UUID; engagement_id?: UUID; entity_id?: UUID | null; document_id: UUID; source_kind: SourceKind;
  row_index: number; txn_date: ISODate | null; description: string; amount_paise: Paise; direction: "dr" | "cr";
  balance_paise: Paise | null; counterparty: string | null; reference: string | null; tax_id: string | null;
  section: string | null; tax_paise: Paise | null; account_code: string | null;
  page_no: number | null; bbox: BBox | null; parser_version: string; superseded?: boolean;
  snippet?: string | null; extra?: Record<string, unknown>;
}
export interface TransactionPatch { account_code?: string | null; description?: string; reason: string }

export type ReconKind = "bank_vs_books" | "ais_vs_books" | "26as_vs_books" | "form16_vs_26as" | "gstr2b_vs_books";
export const RECON_KINDS: { kind: ReconKind; label: string }[] = [
  { kind: "bank_vs_books", label: "Bank vs books" },
  { kind: "ais_vs_books", label: "AIS vs books" },
  { kind: "26as_vs_books", label: "26AS / Form 168 vs books" },
  { kind: "form16_vs_26as", label: "Form 16 vs 26AS" },
  { kind: "gstr2b_vs_books", label: "GSTR-2B vs purchase register" },
];
export interface ReconSummary {
  matched?: number; exceptions?: number;
  left_total_paise?: Paise; right_total_paise?: Paise; difference_paise?: Paise;
  [k: string]: unknown;
}
export interface ReconRun {
  id: UUID; kind: ReconKind; rule_pack: string; engine_version: string; input_hash: string;
  summary: ReconSummary; created_at: ISODateTime; status?: string; engagement_id?: UUID;
}
export interface Match {
  id: UUID; left_txn_id: UUID; right_txn_id: UUID; match_type: "exact" | "tolerance" | "manual" | string;
  diff_paise: Paise; date_diff_days: number; left_txn?: Transaction; right_txn?: Transaction;
}
export type ExceptionStatus = "open" | "resolved" | "waived";
export type Severity = "low" | "medium" | "high" | "critical";
export interface AIExplanation {
  text: string; hypotheses: string[]; next_evidence: string[];
  citations: Citation[]; draft: true;
}
export interface ReconException {
  id: UUID; stable_key: string; kind: string; severity: Severity; amount_paise: Paise;
  left_txn: Transaction | null; right_txn: Transaction | null; candidates: (Transaction | { id: UUID; [k: string]: unknown })[];
  status: ExceptionStatus; disposition: string | null; reason: string | null;
  assignee_id: UUID | null; due_date: ISODate | null; ai_explanation: AIExplanation | null;
  resolved_by: UUID | null; resolved_at: ISODateTime | null; run_id?: UUID; recon_kind?: ReconKind;
}
export interface ResolveIn { disposition: string; reason: string; match_txn_id?: UUID | null }
export interface ExceptionPatch { assignee_id?: UUID | null; due_date?: ISODate | null }
export interface RulePack { code: string; jurisdiction: string; tax_year: string; version: string; status: string; approved_by?: string | null; content?: unknown }

/** Public bank-reconciliation checker (F-061). Nothing is stored. */
export interface PublicBankRecResult {
  summary: ReconSummary;
  matches?: { left: Partial<Transaction>; right: Partial<Transaction>; match_type: string; diff_paise?: Paise }[];
  exceptions?: { kind: string; amount_paise: Paise; description?: string; txn_date?: ISODate | null; side?: string; [k: string]: unknown }[];
  cta?: { text?: string; url?: string } | string;
  synthetic?: boolean;
  [k: string]: unknown;
}

// ───────────────────────────── WP (workpapers) ─────────────────────────────

export interface Template { code: string; name: string; version: string; description?: string; source?: "builtin" | "marketplace" | string; dsl?: unknown }
export type WorkpaperStatus = "draft" | "in_review" | "approved" | "rejected" | "stale" | string;
export interface Workpaper {
  id: UUID; engagement_id: UUID; template_code: string; template_version: string; version: number;
  status: WorkpaperStatus; manifest: Record<string, unknown>; prepared_by: UUID | null;
  submitted_at: ISODateTime | null; approved_by: UUID | null; approved_at: ISODateTime | null; created_at: ISODateTime;
  has_binder?: boolean; stale?: boolean; reject_reason?: string | null;
}
export interface ReproduceOut { match: boolean; original_hash?: string; reproduced_hash?: string; [k: string]: unknown }
export interface Completeness {
  score: number; // 0..100
  components: { matched: number; reviewed: number; unreviewed: number; missing: number; critical_gaps: (string | { label?: string; message?: string; ref_type?: string; ref_id?: UUID })[] };
}
export interface Schedule {
  code: string; title?: string; tax_year?: string; regulation_version?: string; rule_pack?: string;
  columns?: string[]; rows?: Record<string, unknown>[]; totals?: Record<string, unknown>; [k: string]: unknown;
}
export interface ComposeOut { dsl: unknown; validation: { ok: boolean; errors?: string[]; warnings?: string[] }; draft?: true; [k: string]: unknown }
export interface MarketplaceTemplate { id: UUID; code: string; name: string; version: string; status: "submitted" | "approved" | "rejected" | "published" | string; description?: string; author?: string; dsl?: unknown }

// ───────────────────────────── AI (gateway & copilot) ─────────────────────────────

export interface Citation { document_id: UUID; page_no: number | null; snippet: string; field_id?: UUID | null; document_name?: string; bbox?: BBox | null }
export interface AskOut { answer: string; citations: Citation[]; abstained: boolean; draft: true }
export interface EvidenceSuggestion { id?: UUID; suggestion: string; gap: { type?: string; ref_id?: UUID; label?: string; [k: string]: unknown } | string; doc_type?: DocType; draft?: true; [k: string]: unknown }
export interface ReviewMemo { text: string; links?: { label?: string; ref_type?: string; ref_id?: UUID; document_id?: UUID; page_no?: number; valid?: boolean }[]; draft: true; [k: string]: unknown }
export interface ChecklistAdvice { items?: { code?: string; label?: string; advice: string }[]; text?: string; draft?: true; [k: string]: unknown }
export interface CodingSuggestion { txn_id: UUID; account_code: string; confidence: number; reason: string; transaction?: Transaction; current_account_code?: string | null }
export interface CodingApplyIn { items: { txn_id: UUID; account_code: string; accept: boolean }[] }
export interface ResearchSource { id?: UUID; title: string; citation?: string; url?: string; effective_from?: ISODate | null; effective_to?: ISODate | null; review_status?: string; jurisdiction?: string }
export interface ResearchOut { answer: string; citations: (ResearchSource & { snippet?: string })[]; abstained: boolean; draft: true; tax_year?: string; [k: string]: unknown }
export interface ScenarioOut {
  results: { name?: string; regime?: string; tax_paise: Paise; taxable_income_paise?: Paise; [k: string]: unknown }[];
  assumptions: Record<string, unknown> | string[]; formula?: string | string[]; limitations?: string[];
  explanation?: string; draft?: true; disclaimer?: string; tax_year?: string; [k: string]: unknown;
}
export interface AIRoute { task: string; provider: string; model: string; enabled?: boolean; eval_score?: number | null; [k: string]: unknown }
export interface AIUsage { [k: string]: unknown }

// ───────────────────────────── PLATFORM ─────────────────────────────

export type ChecklistStatus = "missing" | "received" | "waived";
export interface ChecklistItem { id: UUID; code: string; label: string; required: boolean; status: ChecklistStatus; waived_reason: string | null; document_id: UUID | null; visible_to_client?: boolean }
export interface Task { id: UUID; engagement_id: UUID; title: string; ref_type: string | null; ref_id: UUID | null; assignee_id: UUID | null; due_date: ISODate | null; status: "open" | "done" | string; created_by?: UUID | null; created_at: ISODateTime; overdue?: boolean }
export interface TaskIn { title: string; ref_type?: string | null; ref_id?: UUID | null; assignee_id?: UUID | null; due_date?: ISODate | null }
export interface Comment { id: UUID; engagement_id?: UUID; ref_type: string; ref_id: UUID; ref_version: string | null; document_id: UUID | null; page_no: number | null; body: string; mentions: UUID[]; author_id: UUID; author_name?: string; created_at: ISODateTime }
export interface CommentIn { ref_type: string; ref_id: UUID; ref_version?: string | null; document_id?: UUID | null; page_no?: number | null; body: string; mentions: UUID[]; engagement_id?: UUID }
export interface PortalRequest { id: UUID; engagement_id: UUID; title: string; checklist_item_ids: UUID[]; status?: string; created_at?: ISODateTime; items?: ChecklistItem[]; engagement_name?: string }
export interface OutboxMessage { id: UUID; engagement_id: UUID | null; channel: "email" | "push" | "whatsapp" | "sms" | string; recipient: string; subject: string | null; body: string; status: "draft" | "approved" | "sent" | "failed" | string; drafted_by_ai: boolean; approved_by: UUID | null; sent_at: ISODateTime | null; created_at: ISODateTime }
export interface ShareLinkOut { id: UUID; token: string; url?: string; expires_at: ISODateTime }
/** Redacted summary (F-060): no names, PANs or amounts beyond what the firm chose to share (assumed). */
export interface PublicShare { engagement?: { name?: string; financial_year?: string; tax_law?: string }; firm?: { name?: string; logo_url?: string | null }; summary?: Record<string, unknown>; exceptions?: { kind: string; severity?: string; amount_paise?: Paise | null; status?: string; [k: string]: unknown }[]; completeness?: Completeness; expires_at?: ISODateTime; redacted?: boolean; [k: string]: unknown }
export interface BillingUsage { credits_used?: number; credits_remaining?: number; credits_included?: number; period_start?: ISODate; period_end?: ISODate; by_kind?: Record<string, number>; [k: string]: unknown }
export interface BillingPlan { code?: string; name?: string; price_paise?: Paise; credits_included?: number; credit_costs?: Record<string, number>; limits?: Record<string, number>; [k: string]: unknown }
export interface DemoStartOut { token: string; firm_id: UUID; engagement_id: UUID }
export interface DemoRunOut { [k: string]: unknown; workpaper?: Workpaper; workpaper_id?: UUID; documents?: Document[]; exceptions?: number }
export interface PublicChecklist { type: string; fy: string; tax_law?: TaxLaw; version?: string; items: { code: string; label: string; required: boolean; note?: string }[]; [k: string]: unknown }
export interface AnalyticsEventIn { event: string; props?: Record<string, unknown>; anon_id?: string }
export interface Funnel { steps?: { event: string; count: number }[]; [k: string]: unknown }
export interface Kpi { key?: string; name: string; value: number | string | null; target?: string | null; unit?: string; [k: string]: unknown }
export interface Branding { logo_url: string | null; primary_color: string | null; custom_domain: string | null; domain_status?: string }
export interface Referral { id?: UUID; code: string; url?: string; signups?: number; activated?: number; created_at?: ISODateTime; [k: string]: unknown }
export interface ReferralLanding { code: string; firm_name?: string; partner_name?: string; valid: boolean; offer?: string; [k: string]: unknown }
export interface DeviceIn { expo_push_token: string; platform: "ios" | "android" }

// ───────────────────────────── INTEG ─────────────────────────────

export interface ImportMapping { id: UUID; name: string; source_kind?: SourceKind; columns: Record<string, string>; [k: string]: unknown }
export interface ImportResult { imported?: number; rejected?: number; rows?: number; reconciled?: boolean; totals?: Record<string, unknown>; exceptions?: unknown[]; [k: string]: unknown }
export interface InboxAddress { address: string }
export interface ApiClient { id: UUID; name: string; scopes: string[]; client_id?: string; client_secret?: string; created_at?: ISODateTime }
export interface Webhook { id: UUID; url: string; events: string[]; secret?: string; active?: boolean; created_at?: ISODateTime }
export interface WebhookDelivery { id: UUID; event: string; status: string; attempts: number; response_code?: number | null; created_at?: ISODateTime }

/** FastAPI error body. `detail` is a string, a validation list, or (for 409 export blocks) structured reasons. */
export interface ApiErrorBody { detail?: string | { msg?: string; loc?: unknown[] }[] | { reasons?: string[]; message?: string; [k: string]: unknown } }
