/**
 * Typed models for the TaxAI API (v1), aligned with the real FastAPI backend.
 *
 * - Request bodies are taken from the generated OpenAPI types (`./openapi.ts`, generated from
 *   docs/openapi.json with `npm run gen:api`), so a backend change shows up as a type error here.
 * - The backend returns plain dicts (no response models), so response shapes are written by hand from
 *   the serializers in services/api/taxai/** and verified against a live API (see docs/INTEGRATION_NOTES.md).
 *
 * Conventions: ids are UUID strings, dates are ISO strings, money is integer paise (`*_paise`).
 */
import type { components } from "./openapi";

type S = components["schemas"];

export type UUID = string;
export type ISODate = string; // "2026-03-31"
export type ISODateTime = string; // "2026-03-31T10:00:00+00:00"
export type Paise = number; // integer paise; never a float
/** [x0, y0, x1, y1] in PDF points, origin top-left. */
export type BBox = [number, number, number, number];

// ───────────────────────────── Auth & tenancy ─────────────────────────────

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

export type SignupIn = S["SignupIn"];
export type LoginIn = S["LoginIn"];
export type AcceptInviteIn = S["AcceptIn"];
export type InvitationIn = S["InviteIn"];

/** POST /auth/signup */
export interface SignupOut { token: string; mfa_passed: boolean; firm_id: UUID; mfa_enroll_required: boolean }
/** POST /auth/login and /auth/accept-invite */
export interface LoginOut {
  token: string;
  mfa_passed: boolean;
  firm_id: UUID | null;
  /** The user has MFA enabled: verify a code. */
  mfa_required: boolean;
  /** The firm requires MFA but the user has not enrolled yet: set it up. */
  mfa_enroll_required: boolean;
}
export type AcceptInviteOut = LoginOut;
export interface MfaSetupOut { secret: string; otpauth_uri: string }
export interface InvitationOut { invitation_id: UUID; token: string }

export interface FirmSettings { require_mfa?: boolean; four_eyes?: boolean; ai_enabled?: boolean; retention_days?: number; analytics_opt_out?: boolean }
export interface Me {
  user: { id: UUID; email: string; name: string; mfa_enabled: boolean };
  firm: { id: UUID; name: string; is_demo: boolean; settings: FirmSettings; theme: Partial<Branding> };
  role: Role;
  client_id: UUID | null;
  firms: { id: UUID; role: Role; name: string }[];
}

export interface Member { user_id: UUID; name: string; email: string; role: Role; client_id: UUID | null }
export type SettingsPatch = S["SettingsIn"];
export type FeatureFlags = Record<string, boolean>;

export interface AuditEvent {
  id: number; actor_id: UUID | null; action: string; entity_type: string; entity_id: string | null;
  before: Record<string, unknown> | null; after: Record<string, unknown> | null; meta: Record<string, unknown>; at: ISODateTime;
}

export type ClientType = "individual" | "huf" | "firm" | "company" | "llp" | "trust" | string;
export interface Client { id: UUID; name: string; pan: string | null; client_type: ClientType }
export type ClientIn = S["ClientIn"];
export interface Entity { id: UUID; name: string; kind: string; parent_id: UUID | null; pan: string | null; gstin: string | null; tan: string | null }
export type EntityIn = S["EntityIn"];

export type EngagementType = "income_tax" | "gst" | "tds" | "audit" | string;
export type TaxLaw = "ITA1961" | "ITA2025";
export interface Engagement {
  id: UUID; client_id: UUID; name: string; financial_year: string; engagement_type: EngagementType;
  jurisdiction: string; tax_law: TaxLaw; status: string; prior_engagement_id: UUID | null; created_at: ISODateTime;
}
export type EngagementIn = S["EngagementIn"];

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

/** GET/PUT /firm/branding (admin view; `verification` only while a custom domain is unverified). */
export interface Branding {
  display_name: string | null; logo_url: string | null; primary_color: string | null; accent_color: string | null;
  custom_domain: string | null; domain_verified: boolean;
  verification?: { type: "TXT"; name: string; value: string; then: string };
}
export type BrandingIn = S["BrandingIn"];
export interface DomainVerifyOut extends Branding { verified: boolean; detail?: string }

// ───────────────────────────── Documents ─────────────────────────────

export type DocStatus = "uploaded" | "processing" | "ready" | "needs_review" | "rejected" | "failed" | "duplicate";
/** Statuses after which a document no longer changes on its own. */
export const DOC_TERMINAL: DocStatus[] = ["ready", "needs_review", "rejected", "failed", "duplicate"];
export type DocType =
  | "bank_statement" | "ledger" | "form16" | "ais" | "tis" | "form26as" | "gstr2b" | "purchase_register"
  | "sales_register" | "invoice" | "salary_slip" | "capital_gains" | "rent_receipt" | "investment_proof" | "other";
export const DOC_TYPES: DocType[] = [
  "bank_statement", "ledger", "form16", "ais", "tis", "form26as", "gstr2b", "purchase_register",
  "sales_register", "invoice", "salary_slip", "capital_gains", "rent_receipt", "investment_proof", "other",
];
export type DocSource = "upload" | "portal" | "mobile" | "share" | "email" | "drive" | "outlook" | "demo" | string;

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
/** Client data consent (3-step journey trust gate): required before firm users upload a client's real documents. */
export interface ClientDataConsent {
  client_id: UUID; required: boolean; accepted: boolean; statement: string; statement_version: string;
  accepted_by: UUID | null; accepted_at: ISODateTime | null; accepted_version: string | null;
}
/** Resumable upload session (F-003): `received` is the offset to send the next chunk from. */
export interface UploadSession {
  id: UUID; engagement_id: UUID; filename: string; size_bytes: number; received: number; chunk_size: number;
  status: "open" | "complete" | "aborted"; document_id: UUID | null;
}
export type DocPatch = S["DocPatch"];
export type DuplicateAction = "keep_both" | "discard" | "supersede";
export interface PageInfo { page_no: number; width: number; height: number; ocr: boolean }
/** words: [x0, y0, x1, y1, text] */
export interface PageDetail extends PageInfo { text: string; words: [number, number, number, number, string][] }

// ───────────────────────────── DOCAI ─────────────────────────────

export type FieldStatus = "auto" | "needs_review" | "confirmed" | "corrected" | "rejected";
export interface ExtractedField {
  id: UUID; document_id: UUID; field_key: string; data_type: "money" | "date" | "text" | "id" | string;
  value_text: string | null; value_paise: Paise | null; value_date: ISODate | null;
  confidence: number; critical: boolean; page_no: number | null; bbox: BBox | null; snippet: string | null;
  extractor: string; parser_version: string; status: FieldStatus;
  /** Why the field was routed to review (DOCAI routing reasons), when known. */
  review_reason: string | null; reviewed_by: UUID | null; reviewed_at: ISODateTime | null;
}
export interface ReviewQueueItem extends ExtractedField {
  document: { id: UUID; original_filename: string; generated_name: string | null; doc_type: string | null };
}
export type FieldAction = "confirm" | "correct" | "reject";
export type FieldPatch = S["FieldReview"];

export type EvidenceRefType = "field" | "transaction";
/** GET /evidence/{ref_type}/{ref_id} */
/** Source preview for files without page images; the referenced row / line / JSON node is highlighted. */
export type SourcePreview = { document_id: UUID; document_name: string; ref: string | null } & (
  | { kind: "table"; sheet: string | null; sheets?: string[]; total_rows: number; highlight_row: number | null; highlight_col: number | null;
      rows: { n: number; cells: string[]; highlight: boolean; gap_after?: boolean }[] }
  | { kind: "text"; total_lines: number; highlight_line: number | null; lines: { n: number; text: string; highlight: boolean }[] }
  | { kind: "json"; path: string | null; breadcrumbs: string[]; text: string; truncated: boolean; highlight: boolean });
export interface Evidence {
  ref_type: EvidenceRefType; ref_id: UUID;
  document_id: UUID; document_name: string; original_filename: string;
  page_no: number | null; bbox: BBox | null; snippet: string | null;
  page_width: number | null; page_height: number | null;
  /** Server-relative URL of the rendered page image ("/v1/documents/…/pages/n/image"); null for CSV/XLSX/TXT rows. */
  image_url: string | null; file_url: string;
  /** False when there is no page image to highlight (row/line evidence): show the snippet instead. */
  available: boolean;
  /** CSV / XLSX / JSON / text sources: rows or lines around this location (GET it for a SourcePreview). */
  preview_url?: string | null;
  parser_version: string;
  // field evidence
  field_key?: string; value_text?: string | null; value_paise?: Paise | null; value_date?: ISODate | null;
  // transaction evidence
  amount_paise?: Paise; direction?: "dr" | "cr"; txn_date?: ISODate | null;
}
export interface DocumentSummary {
  total: number;
  by_type: Record<string, number>;
  by_status: Record<string, number>;
  by_language: Record<string, number>;
  fields_needing_review: number;
  critical_fields_needing_review: number;
  anomaly_hints: number;
  quality_flags: { document_id: UUID; name: string; flags: string[] }[];
  duplicates: { document_id: UUID; name: string; duplicate_of: UUID; [k: string]: unknown }[];
  versions: { document_id: UUID; name: string; version_of: UUID; [k: string]: unknown }[];
  index: { document_id: UUID; generated_name: string | null; original_filename: string; doc_type: string | null; status: DocStatus }[];
}
export interface AnomalyHint {
  id: UUID; code: string; severity: "info" | "low" | "medium" | "high" | string; message: string;
  page_no: number | null; bbox: BBox | null; field_keys: string[]; details: Record<string, unknown>; engine_version: string;
}
export interface AnomalyReport { document_id: UUID; informational: true; disclaimer: string; hints: AnomalyHint[] }
export interface DocInsight {
  document_id: UUID;
  language: { language: string; name: string; mixed: boolean; primary_script: string; scripts: Record<string, number> } | null;
  classification: { doc_type: string; confidence: number; method: string; best_candidate?: string; scores?: Record<string, number> } | null;
  period: { start: ISODate; end: ISODate; key: string } | null;
  quality: string[];
  engine_version: string;
  [k: string]: unknown;
}
export interface EvalRun {
  id: UUID; pack: string; engine_version: string; ai_route: string | null;
  metrics: Record<string, number | null>; breakdown: Record<string, unknown>; thresholds: Record<string, number>;
  failures: unknown[]; regressions: unknown[]; passed: boolean; baseline_run_id: UUID | null; triggered_by: UUID | null; created_at: ISODateTime;
}

// ───────────────────────────── RECON ─────────────────────────────

export type SourceKind = "bank" | "ledger" | "ais" | "tis" | "26as" | "form16" | "gstr2b" | "purchase" | "sales" | "invoice"
  | "salary_slip" | "rent_receipt" | "capital_gains";  // the last three come from parsed documents only (not imports)
export const SOURCE_KINDS: SourceKind[] = ["bank", "ledger", "ais", "tis", "26as", "form16", "gstr2b", "purchase", "sales", "invoice"];
export interface Transaction {
  id: UUID; engagement_id: UUID; entity_id: UUID | null; document_id: UUID; document_name: string | null; source_kind: SourceKind;
  row_index: number; txn_date: ISODate | null; description: string; amount_paise: Paise; direction: "dr" | "cr";
  balance_paise: Paise | null; counterparty: string | null; reference: string | null; tax_id: string | null;
  section: string | null; tax_paise: Paise | null; account_code: string | null;
  page_no: number | null; bbox: BBox | null; snippet: string | null; parser_version: string; superseded: boolean;
  extra: Record<string, unknown>;
  evidence: { document_id: UUID; page_no: number | null; bbox: BBox | null; snippet: string | null; row_index: number };
}
export type TransactionPatch = S["TxnPatch"];

export type ReconKind = "bank_vs_books" | "ais_vs_books" | "26as_vs_books" | "form16_vs_26as" | "gstr2b_vs_books"
  | "form16_vs_salary_slips" | "ais_vs_26as" | "tis_vs_ais" | "ais_interest_vs_bank" | "capital_gains_vs_ais" | "rent_vs_hra";
export const RECON_KINDS: { kind: ReconKind; label: string }[] = [
  { kind: "bank_vs_books", label: "Bank vs books" },
  { kind: "ais_vs_books", label: "AIS / TIS vs books" },
  { kind: "26as_vs_books", label: "26AS / Form 168 vs books" },
  { kind: "form16_vs_26as", label: "Form 16 vs 26AS" },
  { kind: "gstr2b_vs_books", label: "GSTR-2B vs purchase register" },
  { kind: "form16_vs_salary_slips", label: "Form 16 vs salary slips" },
  { kind: "ais_vs_26as", label: "AIS vs 26AS" },
  { kind: "tis_vs_ais", label: "TIS vs AIS" },
  { kind: "ais_interest_vs_bank", label: "AIS interest vs bank" },
  { kind: "capital_gains_vs_ais", label: "Capital gains vs AIS" },
  { kind: "rent_vs_hra", label: "Rent receipts vs HRA" },
];
/** GET /engagements/{id}/reconciliations/available: whether a kind can run on the documents held now. */
export interface ReconAvailability {
  kind: ReconKind; label: string; ready: boolean;
  /** What to upload first, e.g. "income / receipts ledger (books other than the bank account)". */
  missing: string[];
  /** Usable rows per source kind (plus bank_ledgers / income_ledgers document counts for the "vs books" kinds). */
  sources_found: Record<string, number>;
}
export interface KindTotal { count: number; amount_paise: Paise }
export interface ReconLegSide {
  count: number; total_paise: Paise; net_paise: Paise; tax_paise: Paise;
  matched_count: number; matched_paise: Paise; unmatched_count: number; unmatched_paise: Paise;
}
export interface ReconLeg {
  left: ReconLegSide; right: ReconLegSide; left_label: string; right_label: string;
  matched: number; matched_exact: number; matched_tolerance: number; tolerance_diff_paise: Paise;
  exceptions: number; exception_amount_paise: Paise; exceptions_by_kind: Record<string, KindTotal>;
  difference_paise: Paise; group_totals: Record<string, unknown>[]; input_hash: string;
}
export interface ReconSummary {
  matched: number; matched_manual: number; matched_exact: number; matched_tolerance: number;
  exceptions: number; exceptions_open: number; exceptions_resolved: number; exceptions_waived: number;
  exceptions_by_kind: Record<string, KindTotal>;
  totals: {
    left_paise: Paise; right_paise: Paise; matched_left_paise: Paise; matched_right_paise: Paise;
    unmatched_left_paise: Paise; unmatched_right_paise: Paise; difference_paise: Paise; exception_amount_paise: Paise;
  };
  legs: Record<string, ReconLeg>;
  rule_pack_status: string; sme_approval_required: boolean; approval_note: string | null;
}
export interface ReconRun {
  id: UUID; engagement_id: UUID; kind: ReconKind; rule_pack: string; engine_version: string; input_hash: string;
  status: string; summary: ReconSummary; params: Record<string, unknown>; created_by: UUID | null; created_at: ISODateTime;
}
export interface Match {
  id: UUID; run_id: UUID; match_type: "exact" | "tolerance" | "manual" | string; diff_paise: Paise; date_diff_days: number | null;
  left_txn_id: UUID; right_txn_id: UUID; left_txn: Transaction | null; right_txn: Transaction | null;
  explanation: string | null; leg: string; details: Record<string, unknown>;
}
export type ExceptionStatus = "open" | "resolved" | "waived" | "obsolete";
export type Severity = "low" | "medium" | "high" | "critical";
/** A ranked possible counterpart for an unmatched row (side "L" = left source, "R" = right source). */
export interface Candidate {
  txn_id: UUID; side: "L" | "R"; rank: number; date: ISODate | null; description: string; amount_paise: Paise;
  direction: "dr" | "cr"; reference: string | null; tax_id: string | null; section: string | null; tax_paise: Paise | null;
  period: string | null; diff_paise: Paise; similarity: number; date_diff_days: number | null; members: UUID[];
  evidence: { document_id: UUID; page_no: number | null; bbox: BBox | null; row_index: number; source_kind: SourceKind; parser_version: string };
}
export interface AICitation { label: string; document_id: UUID; page_no: number | null; bbox: BBox | null; snippet: string | null; txn_id?: UUID; field_id?: UUID }
export interface AIExplanation {
  text: string;
  hypotheses: { text: string; likelihood: string; citations: string[] }[];
  next_evidence: string[];
  citations: AICitation[];
  draft: boolean; status: "draft" | "approved"; label: string; numeric_check: string;
  evidence_hash: string; model: string; route: string; generated_at: ISODateTime; generated_by: UUID | null;
  approved_by?: UUID; approved_at?: ISODateTime;
  /** Set when the external model's answer failed the checks and the rule-based explanation replaced it. */
  fallback?: { reason: string; detail: string; rejected_route: string; rejected_model: string; numbers: string[] } | null;
}
export interface ReconException {
  id: UUID; stable_key: string; kind: string; recon_kind: ReconKind; run_id: UUID; engagement_id: UUID;
  severity: Severity; amount_paise: Paise;
  left_txn_id: UUID | null; right_txn_id: UUID | null; left_txn: Transaction | null; right_txn: Transaction | null;
  candidates: Candidate[];
  status: ExceptionStatus; disposition: string | null; reason: string | null;
  assignee_id: UUID | null; due_date: ISODate | null; overdue: boolean; ai_explanation: AIExplanation | null;
  resolved_by: UUID | null; resolved_at: ISODateTime | null;
  /** Deterministic engine explanation (not AI). */
  explanation: string | null; leg: string; details: Record<string, unknown>; created_at: ISODateTime;
}
export type ResolveIn = S["ResolveIn"];
export type ExceptionPatch = S["ExceptionPatch"];
export interface Disposition { code: string; label: string }
export interface RulePack {
  id: UUID; code: string; version: string; jurisdiction: string; tax_year: string; tax_law: TaxLaw; applies_to: string[];
  status: string; approved_by: UUID | null; approval_note: string | null; sme_approval_required: boolean; kinds: string[];
  /** Only on GET /rule-packs/{code}. */
  content?: Record<string, unknown>;
}

/** Public bank-reconciliation checker (F-061). Nothing is stored. */
export interface PublicRecRow { line: number; date: ISODate | null; description: string; reference: string | null; direction: "in" | "out"; amount_paise: Paise; amount: string }
export interface PublicBankRecResult {
  tool: string; sample: boolean; stored: false; engine_version: string; disclaimer: string;
  rules: { date_window_days: number; amount_tolerance_paise: Paise; note: string };
  detected: Record<"bank" | "ledger", { columns: Record<string, string>; rows: number; header_line: number }>;
  summary: {
    bank_rows: number; ledger_rows: number; bank_net_paise: Paise; ledger_net_paise: Paise; bank_net: string; ledger_net: string;
    difference_paise: Paise; difference: string; matched: number; matched_exact: number; matched_tolerance: number;
    discrepancies: number; discrepancies_by_kind: Record<string, KindTotal>;
  };
  matches: { match_type: string; bank_row: PublicRecRow; ledger_row: PublicRecRow; diff_paise: Paise; date_diff_days: number; explanation: string }[];
  discrepancies: {
    kind: string; severity: Severity; amount_paise: Paise; amount: string; explanation: string;
    bank_row: PublicRecRow | null; ledger_row: PublicRecRow | null; candidates: unknown[];
  }[];
  truncated: boolean; warnings: string[];
  cta: { headline: string; text: string; signup_url: string; demo_url: string };
}

// ───────────────────────────── WP (workpapers) ─────────────────────────────

/** A template checked against one engagement: `ready` = at least one schedule has rows; `missing` = documents still needed. */
export type EngagementTemplate = Template & {
  applies: boolean; ready: boolean; missing: string[]; empty_sections: string[];
  sections: { id: string; title: string; rows: number; needs: string }[];
};
export interface Template {
  code: string; version: string; name: string; description: string; engagement_types: string[]; sheets: string[];
  source: "builtin" | "marketplace" | "firm" | string; status: string; reviewed: boolean; dsl_hash: string | null; review: string | null;
  /** Only on GET /templates/{code}. */
  dsl?: Record<string, unknown>;
}
/** prepared → in_review → approved | rejected (→ submit again). */
export type WorkpaperStatus = "prepared" | "in_review" | "approved" | "rejected" | "draft";
export interface Verification { ok: boolean; checker: string; formulas_checked: number; assertions_checked: number; cells_scanned: number; errors: unknown[]; checked_at: ISODateTime }
export interface WorkpaperManifest {
  builder: string;
  template: { code: string; version: string; dsl_hash: string | null; source: string };
  engine_version: string; input_hash: string;
  frozen: {
    parser_versions: string[]; rule_packs: string[]; recon_engine_versions: string[];
    recon_runs: { id: UUID; kind: string; rule_pack: string; input_hash: string }[];
    documents: { id: UUID; sha256: string }[];
  };
  tax_year: string; tax_law: TaxLaw; generated_at: ISODateTime;
  outputs: Record<string, { content_hash: string; xlsx_sha256: string; binder_sha256: string; verification: Verification; sources: number; binder_index?: Record<string, unknown> }>;
  verification: Verification;
  totals_check?: { ok: boolean; [k: string]: unknown };
}
export interface WorkpaperReview { action: "submitted" | "approved" | "rejected" | string; actor_id: UUID; reason: string | null; at: ISODateTime }
export interface Workpaper {
  id: UUID; engagement_id: UUID; template_code: string; template_version: string; version: number;
  status: WorkpaperStatus; label: "DRAFT" | "APPROVED" | string; prepared_by: UUID | null;
  submitted_at: ISODateTime | null; approved_by: UUID | null; approved_at: ISODateTime | null; created_at: ISODateTime;
  manifest: WorkpaperManifest; summary: Record<string, unknown> | null; reviews: WorkpaperReview[];
}
export interface HashCheck { expected: string; actual: string; match: boolean }
export interface ReproduceOut {
  workpaper_id: UUID; rendition: string; frozen: Record<string, unknown>;
  engine_version_match: boolean; template_hash_match: boolean;
  input_hash: HashCheck; content_hash: HashCheck; xlsx_sha256: HashCheck; verification: Verification;
  live_inputs_changed_since_generation: boolean; reproduced: boolean;
}
export interface Completeness {
  score: number; raw_score: number; capped: boolean; cap: number | null;
  components: {
    matched: number; reviewed: number; auto_accepted: number; unreviewed: number;
    missing: { id: UUID; code: string; label: string }[];
    open_exceptions: Record<Severity, number>;
    resolved_exceptions: number; stale_rollforward: number;
    critical_gaps: { type: string; ref_id: UUID | null; detail: string }[];
    subscores: Record<"evidence" | "matching" | "review" | "exceptions", number>;
    weights: Record<"evidence" | "matching" | "review" | "exceptions", number>;
  };
  explanation: string;
}
/** One cell of a schedule preview. Money/formula values are paise; `ref` links the figure to its evidence. */
export interface ScheduleCell {
  kind: "blank" | "text" | "date" | "money" | "int" | "formula";
  value: string | number | null;
  ref?: { type: EvidenceRefType; id: UUID };
  name?: string;
  style?: "title" | "header" | "total" | "subtotal" | "warn" | "ok" | "stale" | string;
}
export interface Schedule {
  code: string; template_code: string; template_version: string; source: string;
  tax_year: string; tax_law: TaxLaw; tax_year_label: string; regulation: string; rule_packs: string[]; input_hash: string;
  sheets: { name: string; title: string; rows: ScheduleCell[][] }[];
  draft: boolean;
}
export interface RollForwardItem {
  id: UUID; kind: "template" | "schedule" | "note" | string; key: string; stale: boolean;
  payload: Record<string, unknown>; current: Record<string, unknown> | null; from_engagement_id: UUID;
  verified_by: UUID | null; verified_at: ISODateTime | null; draft?: boolean;
}
export interface WorkpaperNote { id: UUID; title: string; body: string; stale: boolean; rolled_from_id: UUID | null; verified_at: ISODateTime | null }
export interface RollForwardOut { from_engagement_id: UUID; created: Record<string, number>; items: RollForwardItem[]; notes?: WorkpaperNote[] }
export interface RollForwardState { items: RollForwardItem[]; notes: WorkpaperNote[]; stale_count: number }
export type ConsolidationIn = S["ConsolidationIn"];
export interface ValidationReport { ok: boolean; checks?: Record<string, boolean>; errors: { check: string; path: string; message: string }[]; warnings: unknown[] }
export interface ComposeOut {
  draft: Record<string, unknown> | null; validation: ValidationReport; ai_draft: true; label: string;
  preview: { totals: Record<string, number>; sheets: { name: string; rows: number }[]; linked_figures: number } | null;
  model: string; route: string; next_step: string;
  /** Set when the external model's draft failed validation and the keyword-based draft replaced it. */
  fallback?: { reason: string; rejected_route: string; rejected_model: string; errors: ValidationReport["errors"] } | null;
}
export interface MarketplaceTemplate {
  id: UUID; code: string; version: string; name: string; description?: string | null;
  status: "submitted" | "published" | "rejected" | "private" | string; reviewed: boolean; visibility: "public" | "private";
  review_notes?: string | null; reviewed_at?: ISODateTime | null; reviewed_by?: UUID | null; author_firm_id?: UUID;
  origin?: string; dsl_hash: string; validation: ValidationReport | null; created_at: ISODateTime;
}
export type MarketplaceSubmitIn = S["SubmitIn"];

// ───────────────────────────── AI (gateway & copilot) ─────────────────────────────

/** Citation for Ask-the-engagement answers. */
export interface Citation { document_id: UUID; page_no: number | null; snippet: string; document_name?: string; field_id?: UUID | null; bbox?: BBox | null }
export interface AskOut {
  answer: string; citations: Citation[]; abstained: boolean; draft: true; reason?: string;
  model_called?: boolean; route?: string; model?: string; removed_unsupported?: number;
  /** Documents not yet reviewed (needs_review / processing) are never searched. */
  unreviewed_documents_skipped?: number;
}
export interface EvidenceSuggestion {
  gap: { type: "exception" | "checklist" | string; id: UUID; kind?: string; label: string };
  suggestion: string; document_types: string[]; source: "ai" | "rules" | string; route: string | null; draft: true;
}
export interface MemoSource { label: string; type: string; id: UUID; url: string | null; validated: boolean }
export interface ReviewMemo {
  id: UUID; engagement_id: UUID; created_at: ISODateTime; title: string;
  sections: { heading: string; statements: { text: string; sources: MemoSource[] }[] }[];
  label: string; status: "draft" | "approved" | string; approved: boolean; draft: boolean; removed_statements: number;
  model: string; route: string; inputs: Record<string, number>;
}
export interface ChecklistAdvice {
  missing: { id: UUID; code: string; label: string; advice: string; source: string }[];
  waived: { id: UUID; code: string; label: string; [k: string]: unknown }[];
  received_count: number; route: string | null; draft: true;
}
export type OutreachIn = S["OutreachIn"];
export interface OutreachOut {
  outbox_message: { id: UUID; status: string; drafted_by_ai: true; channel: string; recipient: string; subject: string; body: string };
  items: { id: UUID; label: string }[]; skipped_waived: unknown[]; source: string; route: string | null; draft: true; note: string;
}
export interface CodingSuggestion {
  id: UUID; txn_id: UUID; description: string; txn_date: ISODate | null; amount_paise: Paise; direction: "dr" | "cr";
  suggested_code: string; confidence: number; reason: string; status: "pending" | "approved" | "corrected" | "rejected" | string;
  final_code: string | null; route: string | null; draft: true;
}
export type CodingApplyIn = S["ApplyIn"];
export interface CodingApplyOut { approved: number; corrected: number; rejected: number; results: { txn_id: UUID; status: string; account_code: string | null }[] }
export interface ResearchSource {
  id: string; act: string; topic: string; section: string; title: string; source_url: string; source_publisher: string;
  effective_from: ISODate | null; effective_to: ISODate | null; review_status: string; last_checked: ISODate; corpus_version: string;
  in_force?: boolean | null;
}
export interface ResearchOut {
  tax_year: string; draft: true; disclaimer: string; excluded_not_in_force: number; answer: string;
  citations: (ResearchSource & { cited_text: string })[]; abstained: boolean; warnings: string[]; review_status: string;
  removed_unsupported: number; model_called?: boolean; route?: string; model?: string; reason?: string;
}
export type ScenarioAssumptions = S["Assumptions"];
export interface RegimeResult {
  tax_year: string; regime: "old" | "new"; age_category: string; resident: boolean;
  income_paise: Record<string, Paise>; standard_deduction_paise: Paise; gross_total_income_paise: Paise;
  deductions_allowed_paise: Record<string, Paise>; deductions_ignored: Record<string, unknown>; total_deductions_paise: Paise;
  taxable_income_paise: Paise; slab_tax_paise: Paise; rebate_87a_paise: Paise; tax_after_rebate_paise: Paise;
  surcharge_paise: Paise; surcharge_marginal_relief_paise: Paise; cess_paise: Paise; total_tax_paise: Paise;
  rates_code: string; rates_version: string; rates_status: string; steps: string[]; assumptions: string[]; limitations: string[];
}
export interface ScenarioOut {
  tax_year: string; results: { old: RegimeResult; new: RegimeResult }; lower_regime: "old" | "new" | null; difference_paise: Paise;
  inputs: { input: string; value_paise: Paise; source: string; sources: unknown[]; overrides_verified: boolean }[];
  assumptions: string[]; formulas: { old: string[]; new: string[] }; limitations: string[];
  rates: { code: string; version: string; status: string };
  explanation: { text: string; source: string; route: string | null; draft: true } | null;
  disclaimer: string; not_filing_advice: true; draft: true;
}
export interface TaxRates { code: string; version: string; status: string; supported_years: string[]; years: Record<string, Record<string, unknown>> }
export interface AIProviderInfo {
  label: string; external: boolean; quality: string; cost: { input_usd_per_mtok: number; output_usd_per_mtok: number; note?: string };
  latency: string; privacy: string; citations: boolean;
}
export interface AISettings {
  ai_enabled: boolean; allowed_providers: string[]; consent: { accepted: boolean; [k: string]: unknown }; consent_version: string;
  retention_days: number | null; forced_offline: boolean; data_handling: Record<string, unknown>; providers: Record<string, AIProviderInfo>;
}
export type AISettingsIn = S["AISettingsIn"];
export interface AIRouteOption { provider: string; approved: boolean; available: boolean; eval_score: number | null; model?: string }
export interface AITaskRoute { effort: string; max_tokens: number; stream: boolean; routes: AIRouteOption[]; effective_order: string[] }
export interface AIRoutes {
  tasks: Record<string, AITaskRoute>; providers: Record<string, AIProviderInfo>; allowed_providers: string[];
  consent: Record<string, unknown>; consent_version: string; forced_offline: boolean;
}
export type AIRoutesIn = S["RoutesIn"];
export interface AIUsageTotals { calls: number; input_tokens: number; output_tokens: number; cost_micros: number }
export interface AIUsage {
  since: ISODateTime; totals: AIUsageTotals; by_task: Record<string, AIUsageTotals>; by_route: Record<string, AIUsageTotals>;
  recent: { at: ISODateTime; task: string; route: string; model: string; input_tokens: number | null; output_tokens: number | null; cost_micros: number; latency_ms: number; redactions: number }[];
  pricing: Record<string, { input_usd_per_mtok: number; output_usd_per_mtok: number }>;
}

// ───────────────────────────── PLATFORM ─────────────────────────────

export type ChecklistStatus = "missing" | "received" | "waived";
export interface ChecklistItem {
  id: UUID; engagement_id: UUID; code: string; label: string; required: boolean; status: ChecklistStatus;
  waived_reason: string | null; document_id: UUID | null; visible_to_client: boolean; template_code: string | null; template_version: string | null;
}
export type ChecklistItemIn = S["ItemIn"];
export type ChecklistItemPatch = S["ItemPatch"];
export interface ChecklistSummary { missing: number; received: number; waived: number; required_missing: number; template_code: string | null; template_version: string | null }
export interface Task {
  id: UUID; engagement_id: UUID; title: string; ref_type: string | null; ref_id: UUID | null; assignee_id: UUID | null;
  due_date: ISODate | null; status: "open" | "done" | string; created_by: UUID | null; created_at: ISODateTime;
  overdue: boolean; days_overdue: number; sla_state: "on_track" | "due_soon" | "overdue" | "done" | string;
}
export type TaskIn = S["TaskIn"];
export type TaskPatch = S["TaskPatch"];
export interface OverdueOut { tasks: Task[]; exceptions: ReconException[]; counts: { tasks: number; exceptions: number } }
export interface Comment {
  id: UUID; engagement_id: UUID; ref_type: string; ref_id: UUID; ref_version: string | null; document_id: UUID | null; page_no: number | null;
  body: string; mentions: UUID[]; author_id: UUID; created_at: ISODateTime;
  /** Current version of the referenced item; `stale` = the comment was made on an older version. */
  current_version: string | null; stale: boolean;
}
export type CommentIn = S["CommentIn"];
export interface Notification { id: UUID; kind: string; title: string; body: string | null; engagement_id: UUID | null; ref_type: string | null; ref_id: UUID | null; read: boolean; created_at: ISODateTime }
export interface PortalRequestItem { id: UUID; code: string; label: string; required: boolean; status: ChecklistStatus }
export interface PortalDocument { id: UUID; original_filename: string; status: DocStatus; size_bytes: number; created_at: ISODateTime; request_id?: UUID }
export interface PortalRequest {
  id: UUID; engagement_id: UUID; title: string; message: string | null; status: "open" | "fulfilled" | "closed" | string;
  due_date: ISODate | null; created_at: ISODateTime; items: PortalRequestItem[];
  /** POST only. */
  outbox_drafts?: UUID[];
  /** GET /portal/requests/{id} only. */
  documents?: PortalDocument[];
}
export type PortalRequestIn = S["RequestIn"];
export interface PortalUploadOut { results: { filename: string; ok: boolean; document?: PortalDocument; error?: string }[] }
export interface OutboxMessage {
  id: UUID; engagement_id: UUID | null; channel: "email" | "push" | "whatsapp" | "sms" | string; recipient: string; subject: string | null; body: string;
  status: "draft" | "approved" | "sent" | "failed" | string; drafted_by_ai: boolean; draft: boolean; approved_by: UUID | null;
  sent_at: ISODateTime | null; created_at: ISODateTime; last_error: string | null;
}
export type OutboxIn = S["DraftIn"];
export type OutboxPatch = S["DraftPatch"];
export interface ShareLink {
  id: UUID; engagement_id: UUID; scope: { type: string; engagement_id: UUID; include_reasons: boolean };
  expires_at: ISODateTime; revoked: boolean; active: boolean; created_by: UUID | null; created_at: ISODateTime;
  /** Only when created. */
  token?: string; url?: string;
}
export type ShareLinkIn = S["ShareIn"];
/** GET /public/share/{token}: redacted exception summary (F-060). */
export interface PublicShare {
  shared_by: string; expires_at: ISODateTime; redacted: boolean; label: string;
  engagement: { financial_year: string; engagement_type: string; tax_law: TaxLaw };
  totals: { exceptions: number; open: number; amount_paise: Paise };
  by_kind: Record<string, KindTotal & { open: number }>;
  exceptions: { ref: string; kind: string; severity: Severity; amount_paise: Paise; txn_date: ISODate | null; status: string; disposition: string | null; reconciliation: string; reason?: string | null }[];
  reconciliations: { kind: string; rule_pack: string; engine_version: string; created_at: ISODateTime }[];
  cta: { text: string; url: string };
}
export interface PlanInfo { name: string; monthly_credits: number; price_paise: Paise; seats: number }
export interface BillingPlans {
  plans: Record<string, PlanInfo>; credit_packs: Record<string, { name: string; credits: number; price_paise: Paise }>;
  credit_rates: Record<string, number>; currency: "INR"; amounts_in: "paise";
}
export interface BillingPlan {
  plan_code: string; plan: PlanInfo; period_start: ISODateTime; period_end: ISODateTime;
  monthly_credits: number; extra_credits: number; allowance: number; used_credits: number; remaining_credits: number;
  credit_rates: Record<string, number>; min_credits_per_file: number; files_you_can_upload: number;
}
export interface BillingUsage {
  period_start: ISODateTime; period_end: ISODateTime;
  by_kind: Record<string, { events: number; quantity: number; credits: number; cost_micros: number; credit_rate: number }>;
  total_credits: number; total_cost_micros: number; total_events: number;
}
export interface UsageEvent { id: number; kind: string; quantity: number; credits: number; cost_micros: number; ref: Record<string, unknown> | null; at: ISODateTime }
export type CheckoutIn = S["CheckoutIn"];
export interface CheckoutOut { payment_id: UUID; order_id: string; key_id: string; amount_paise: Paise; currency: "INR"; name: string; mode: "fake" | "test" | "live" | string }

export type DemoStartIn = S["StartIn"];
export interface DemoStartOut {
  token: string; firm_id: UUID; engagement_id: UUID; client_id: UUID; expires_at: ISODateTime; synthetic: true;
  /** Steps already completed (resuming a visitor's demo). */
  steps: string[];
}
export type DemoStepName = "upload" | "analyze" | "download";
export interface DemoStep {
  step: DemoStepName; status: "pending" | "done" | "ready" | "failed" | "blocked" | string; at?: ISODateTime;
  files?: { ok: boolean; filename: string; document_id?: UUID; declared_type?: string; error?: string }[];
  runs?: { kind: ReconKind; ok: boolean; run_id?: UUID; summary?: ReconSummary; error?: string }[];
  template_code?: string; workpaper_id?: UUID; reasons?: string[]; error?: string;
}
export interface DemoState {
  engagement_id: UUID; synthetic: true; steps: DemoStep[];
  documents: { id: UUID; filename: string; doc_type: string | null; status: DocStatus; page_count: number | null }[];
  workpaper_id: UUID | null; download_url: string;
}
export type DemoRunOut = DemoState;

export interface PublicChecklist {
  engagement_type: string; financial_year: string; tax_law: TaxLaw; period_label: string; template_code: string; template_version: string;
  items: { code: string; label: string; required: boolean }[];
  jurisdiction: string; disclaimer: string; cta: { text: string; demo_url: string; signup_url: string };
}
/** Engagement types accepted by GET /public/tools/checklist?type=… */
export const CHECKLIST_TYPES: [string, string][] = [
  ["income_tax_salaried", "Income tax — salaried individual"],
  ["income_tax_business", "Income tax — business / profession"],
  ["gst", "GST"],
  ["tds", "TDS"],
  ["audit", "Tax audit"],
];
export type AnalyticsEventIn = S["EventIn"];
/** Allowlisted event names (taxai.analytics.events.EVENTS); anything else is rejected with 422. */
export type AnalyticsEvent =
  | "landing_viewed" | "demo_started" | "sample_workbook_downloaded" | "checklist_tool_used" | "bank_rec_tool_used"
  | "sample_run" | "upload_completed" | "document_processed" | "review_opened" | "field_reviewed" | "exception_resolved"
  | "review_completed" | "workpaper_generated" | "export_downloaded" | "demo_export" | "session_started" | "signup_completed"
  | "engagement_created" | "share_link_created" | "share_link_viewed" | "referral_clicked" | "referral_redeemed"
  | "checkout_started" | "plan_changed";
export interface Funnel { days: number; actors: number; steps: { step: string; actors: number; conversion_from_previous: number | null }[] }
export interface Kpi { value: number | null; target: string; unit: string; definition: string; n: number; measured: boolean; [k: string]: unknown }
export interface Kpis { firm: Record<string, Kpi>; not_computed: Record<string, string> }
export interface Referral {
  id: UUID; code: string; kind: "firm" | "partner" | string; label: string | null; active: boolean; invite_url: string;
  clicks: number; signups: number; reward_credits: number; created_at: ISODateTime;
}
export interface ReferralLanding { valid: boolean; kind?: string; referred_by?: string; invite_url?: string; cta?: { text: string; demo_url: string; signup_url: string } }
export interface RetentionPolicy { retention_days: number; default_days: number; applies_to: string; change_via: string }
export type DeviceIn = S["DeviceIn"];
export interface Device { id: UUID; platform: string; created_at?: ISODateTime }

// ───────────────────────────── INTEG ─────────────────────────────

export type MappingConfig = S["MappingConfig"];
export interface ImportMapping { id: string; name: string; version: number; config: MappingConfig; builtin: boolean; created_at?: ISODateTime }
export type ImportMappingIn = S["MappingIn"];
export interface ImportRun {
  id: UUID; engagement_id: UUID; document_id: UUID | null; kind: string; mapping_ref: string; mapping_version: string;
  status: "done" | "failed" | "rejected" | string; summary: Record<string, unknown>; errors: unknown[]; created_at: ISODateTime;
}
export interface TallyImportOut extends ImportRun { document?: Document; mapping_exceptions?: TallyMappingExceptions }
export interface TallyMappingExceptions {
  known_ledgers: number;
  unknown_ledgers: { ledger: string; mapped_to: string | null; lines: number; dr_paise: Paise; cr_paise: Paise; transaction_ids: UUID[] }[];
  uncoded_transactions: UUID[]; action: string;
}
export interface TallyExportReport {
  vouchers_exported: number; excluded: { transaction_ids: UUID[]; reason: string; ledgers: string[] }[]; excluded_count: number;
  dr_paise: Paise; cr_paise: Paise; verified: boolean; verification: string; format: string; mapping_exceptions: TallyMappingExceptions;
}
export interface TallyLedger { id?: UUID; name: string; parent?: string | null; [k: string]: unknown }
export interface ExportRun {
  id: UUID; engagement_id: UUID; kind: string; mapping_code: string; mapping_version: string; exported_count: number; rejected_count: number;
  rejects: unknown[]; summary: Record<string, unknown>; output_sha256: string | null; created_at: ISODateTime;
}
export interface InboxAddress { id: UUID; engagement_id: UUID; address: string; active: boolean; consent_id: UUID | null; created_at: ISODateTime }
export interface InboundItem {
  id: UUID; engagement_id: UUID; source: string; inbound_email_id: UUID | null; external_ref: string | null; filename: string;
  sha256: string; size_bytes: number; status: "ingested" | "held" | "discarded" | "rejected" | string; reason: string | null;
  detection: Record<string, unknown> | null; document_id: UUID | null; resolved_by: UUID | null; resolved_at: ISODateTime | null; created_at: ISODateTime;
}
export interface IntegrationConsent { id: UUID; source: string; user_id: UUID | null; engagement_id: UUID | null; scope: string; granted_at: ISODateTime; revoked_at: ISODateTime | null; active: boolean }
export type ConsentIn = components["schemas"]["taxai__integrations__api__ConsentIn"];
export interface ZohoStatus {
  connected: boolean; id?: UUID; status?: string; scopes?: string[]; api_domain?: string | null;
  organizations?: { organization_id: string; name: string; [k: string]: unknown }[] | null; connected_by?: UUID | null; created_at?: ISODateTime;
}
export interface CloudImportOut { results: { external_ref: string; ok: boolean; item?: InboundItem; error?: string }[] }
/** Scopes accepted by POST /api-clients (taxai.integrations.public.SCOPES). */
export const API_SCOPES = ["engagements:read", "documents:read", "documents:write", "transactions:read", "workpapers:read"] as const;
/** Events accepted by POST /webhooks (taxai.integrations.webhooks.EVENTS). */
export const WEBHOOK_EVENTS = ["document.processed", "recon.completed", "workpaper.status_changed", "ping"] as const;
export interface ApiClient {
  id: UUID; name: string; key_prefix: string; scopes: string[]; rate_limit_per_minute: number; active: boolean;
  created_at: ISODateTime; last_used_at: ISODateTime | null; revoked_at: ISODateTime | null;
  /** Only when created. */
  api_key?: string; note?: string;
}
export type ApiClientIn = S["ApiClientIn"];
export interface Webhook {
  id: UUID; url: string; events: string[]; description: string | null; active: boolean; created_at: ISODateTime;
  /** Only when created. */
  secret?: string; note?: string;
}
export type WebhookIn = S["WebhookIn"];
export interface WebhookDelivery {
  id: UUID; subscription_id: UUID; event_type: string; event_id: string; status: "pending" | "delivered" | "failed" | string;
  attempts: number; last_status_code: number | null; last_error: string | null;
  attempt_log: { at: ISODateTime; attempt: number; status_code: number | null; error: string | null; duration_ms: number }[];
  payload: Record<string, unknown>; delivered_at: ISODateTime | null; created_at: ISODateTime;
}
export interface ItrExport {
  mapping: { code: string; version: string; status: string; form: string }; draft: true;
  itr: Record<string, unknown>; exported_items: unknown[];
  schedules: Record<string, Record<string, unknown>[]>;
  reject_report: { reason: string; field_id?: UUID; field_key?: string; document_id?: UUID; document_name?: string; page_no?: number | null; status?: string }[];
  disclaimer: string; export_run_id: UUID;
}

/** FastAPI error body. `detail` is a string, a validation list, or a structured object (e.g. export blocks). */
export interface ApiErrorBody { detail?: string | { msg?: string; loc?: unknown[] }[] | { reasons?: unknown[]; message?: string; [k: string]: unknown } }
