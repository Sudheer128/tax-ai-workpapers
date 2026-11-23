/**
 * API types typed from docs/API_CONTRACT.md (v1). Shapes of CORE endpoints match the implemented
 * backend exactly (auth/api.py, tenancy/api.py, documents/api.py). Shapes of modules still being built
 * are marked "contract assumption" and are kept permissive (optional fields) so the screens degrade
 * gracefully. The integrator can replace this file with packages/shared-ts.
 */

export type UUID = string;
export type ISODate = string;
/** Money is always integer paise. */
export type Paise = number;

export type Role = "firm_admin" | "preparer" | "reviewer" | "client";

// ---------- CORE: auth ----------
export interface LoginResponse {
  token: string;
  mfa_passed: boolean;
  firm_id: UUID | null;
  mfa_required: boolean;
  mfa_enroll_required: boolean;
}
export interface MfaSetupResponse {
  secret: string;
  otpauth_uri: string;
}
export interface FirmTheme {
  logo_url?: string | null;
  primary_color?: string | null;
  accent_color?: string | null;
  custom_domain?: string | null;
  [k: string]: unknown;
}
export interface Me {
  user: { id: UUID; email: string; name: string; mfa_enabled: boolean };
  firm: {
    id: UUID;
    name: string;
    is_demo: boolean;
    settings: { four_eyes?: boolean; ai_enabled?: boolean; require_mfa?: boolean; [k: string]: unknown };
    theme: FirmTheme | null;
  };
  role: Role;
  client_id: UUID | null;
  firms: { id: UUID; role: Role; name: string }[];
}
export interface Member {
  user_id: UUID;
  name: string;
  email: string;
  role: Role;
  client_id: UUID | null;
}

// ---------- CORE: workspace ----------
export interface Client {
  id: UUID;
  name: string;
  pan: string | null;
  client_type: string;
}
export interface Engagement {
  id: UUID;
  client_id: UUID;
  name: string;
  financial_year: string;
  engagement_type: string;
  jurisdiction: string;
  tax_law: "ITA1961" | "ITA2025" | string;
  status: string;
  prior_engagement_id: UUID | null;
  created_at: ISODate;
}

// ---------- CORE: documents ----------
export type DocumentStatus =
  | "uploaded"
  | "processing"
  | "ready"
  | "needs_review"
  | "rejected"
  | "failed"
  | "duplicate";
export type UploadSource = "upload" | "portal" | "mobile" | "share" | "email" | "drive" | "outlook" | "demo";

export interface TaxDocument {
  id: UUID;
  engagement_id: UUID;
  entity_id: UUID | null;
  original_filename: string;
  generated_name: string | null;
  mime: string;
  size_bytes: number;
  source: UploadSource;
  status: DocumentStatus;
  error: string | null;
  doc_type: string | null;
  doc_type_confidence: number | null;
  page_count: number | null;
  duplicate_of: UUID | null;
  version_of: UUID | null;
  language: string | null;
  quality_flags: (string | { code?: string; message?: string; [k: string]: unknown })[];
  sha256?: string;
  created_at: ISODate;
  field_count?: number;
  needs_review_count?: number;
}
export interface PageInfo {
  page_no: number;
  width: number;
  height: number;
  ocr: boolean | null;
}
export interface UploadFileResult {
  filename: string;
  ok: boolean;
  document?: TaxDocument;
  error?: string;
}
export interface UploadResponse {
  results: UploadFileResult[];
}

// ---------- DOCAI-B ----------
export type BBox = [number, number, number, number];
export interface ExtractedField {
  id: UUID;
  field_key: string;
  data_type: string;
  value_text: string | null;
  value_paise: Paise | null;
  value_date: string | null;
  confidence: number | null;
  critical: boolean;
  page_no: number | null;
  bbox: BBox | null;
  snippet: string | null;
  extractor: string | null;
  parser_version: string | null;
  status: string;
}
export type EvidenceRefType = "field" | "transaction";
export interface Evidence {
  document_id: UUID;
  document_name: string;
  page_no: number;
  bbox: BBox | null;
  snippet: string | null;
  page_width: number;
  page_height: number;
  image_url: string;
}

// ---------- RECON ----------
/** contract assumption: canonical transaction row "incl. evidence fields". */
export interface Transaction {
  id: UUID;
  source_kind?: string;
  txn_date?: string | null;
  date?: string | null;
  description?: string | null;
  amount_paise?: Paise | null;
  account_code?: string | null;
  document_id?: UUID | null;
  page_no?: number | null;
  bbox?: BBox | null;
  snippet?: string | null;
  [k: string]: unknown;
}
export type ExceptionStatus = "open" | "resolved" | "waived" | string;
export interface AiExplanation {
  text: string;
  hypotheses?: string[];
  next_evidence?: string[];
  citations?: Citation[];
  draft: true;
}
export interface ReconException {
  id: UUID;
  stable_key: string;
  kind: string;
  severity: string;
  amount_paise: Paise | null;
  left_txn: Transaction | null;
  right_txn: Transaction | null;
  candidates: Transaction[];
  status: ExceptionStatus;
  disposition: string | null;
  reason: string | null;
  assignee_id: UUID | null;
  due_date: string | null;
  ai_explanation: AiExplanation | null;
  resolved_by: UUID | null;
  resolved_at: ISODate | null;
}

// ---------- WP ----------
/** contract assumption: workpaper fields beyond id/status. */
export interface Workpaper {
  id: UUID;
  engagement_id: UUID;
  template_code: string;
  template_version?: string;
  status: "draft" | "in_review" | "approved" | "rejected" | string;
  created_by?: UUID | null;
  submitted_by?: UUID | null;
  approved_by?: UUID | null;
  reject_reason?: string | null;
  stale?: boolean;
  created_at?: ISODate;
  [k: string]: unknown;
}
export interface Completeness {
  score: number;
  components: {
    matched: number;
    reviewed: number;
    unreviewed: number;
    missing: number;
    critical_gaps: (string | { label?: string; [k: string]: unknown })[];
  };
}

// ---------- AI ----------
export interface Citation {
  document_id: UUID;
  page_no: number;
  snippet: string;
  field_id?: UUID | null;
}
export interface AskResponse {
  answer: string;
  citations: Citation[];
  abstained: boolean;
  draft: true;
}
/** contract assumption: response item of POST /engagements/{id}/coding-suggestions. */
export interface CodingSuggestion {
  txn_id: UUID;
  description?: string | null;
  amount_paise?: Paise | null;
  txn_date?: string | null;
  current_account_code?: string | null;
  account_code: string;
  confidence?: number | null;
  reason?: string | null;
}
export interface CodingApplyItem {
  txn_id: UUID;
  account_code: string;
  accept: boolean;
}

// ---------- PLATFORM ----------
/** contract assumption: status ∈ missing | received | waived (F-007). */
export interface ChecklistItem {
  id: UUID;
  code?: string;
  label: string;
  required?: boolean;
  status: "missing" | "received" | "waived" | string;
  waived_reason?: string | null;
  document_ids?: UUID[];
}
/** contract assumption */
export interface Task {
  id: UUID;
  engagement_id: UUID | null;
  title: string;
  description?: string | null;
  assignee_id?: UUID | null;
  due_date?: string | null;
  status: "open" | "done" | string;
  overdue?: boolean;
  ref_type?: string | null;
  ref_id?: UUID | null;
}
/** contract assumption */
export interface Comment {
  id: UUID;
  ref_type: string;
  ref_id: UUID;
  ref_version?: string | number | null;
  document_id?: UUID | null;
  page_no?: number | null;
  body: string;
  mentions: UUID[];
  author_id?: UUID;
  author_name?: string | null;
  created_at?: ISODate;
}
export interface CommentIn {
  ref_type: string;
  ref_id: UUID;
  ref_version?: string | number | null;
  document_id?: UUID | null;
  page_no?: number | null;
  body: string;
  mentions: UUID[];
}
/** contract assumption */
export interface PortalRequest {
  id: UUID;
  engagement_id: UUID;
  title: string;
  checklist_item_ids: UUID[];
  status?: string;
  items?: ChecklistItem[];
  created_at?: ISODate;
}
/** contract assumption */
export interface OutboxMessage {
  id: UUID;
  engagement_id?: UUID | null;
  channel: string;
  to?: string | null;
  subject?: string | null;
  body: string;
  status: "draft" | "approved" | "sent" | string;
  draft?: boolean;
  approved_by?: UUID | null;
  created_at?: ISODate;
}
export interface DemoStartResponse {
  token: string;
  firm_id: UUID;
  engagement_id: UUID;
}
