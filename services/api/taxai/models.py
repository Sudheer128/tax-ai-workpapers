"""Canonical data model (F-018), designed so V2 features are additive.

Conventions:
- Money is BIGINT paise (`*_paise`). Never floats.
- Every tenant-scoped table has `firm_id` and is listed in TENANT_TABLES (RLS).
- Extracted values always carry provenance: document, page, bbox, snippet, parser version.
"""
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint, Index,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


def pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def firm_fk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("firms.id", ondelete="CASCADE"), index=True)


def created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- tenancy & identity

class Firm(Base):
    __tablename__ = "firms"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)  # anonymous synthetic trials (F-001/F-004)
    # four_eyes, ai_enabled, retention_days, allowed_ai_routes ...
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)
    theme: Mapped[dict] = mapped_column(JSONB, default=dict)  # logo, colours, custom domain (F-056)
    created_at: Mapped[datetime] = created()


class User(Base):
    """Global identity; access to a firm is via Membership."""
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(300))
    mfa_secret_enc: Mapped[str | None] = mapped_column(Text)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created()


class Membership(Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("firm_id", "user_id"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(30))  # firm_admin | preparer | reviewer | client
    client_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # set for client role
    created_at: Mapped[datetime] = created()


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[uuid.UUID] = pk()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    firm_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    mfa_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created()


class FeatureFlag(Base):
    __tablename__ = "feature_flags"
    __table_args__ = (UniqueConstraint("firm_id", "key"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    key: Mapped[str] = mapped_column(String(80))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)


# ---------------------------------------------------------------- engagements

class Client(Base):
    __tablename__ = "clients"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    name: Mapped[str] = mapped_column(String(200))
    pan: Mapped[str | None] = mapped_column(String(10))
    client_type: Mapped[str] = mapped_column(String(30), default="individual")
    created_at: Mapped[datetime] = created()


class ClientDataConsent(Base):
    """Trust gate before real client data is uploaded (3-step journey, step 1): who confirmed the firm may process
    this client's documents, when, and against which wording."""
    __tablename__ = "client_data_consents"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    statement_version: Mapped[str] = mapped_column(String(20))
    accepted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    accepted_at: Mapped[datetime] = created()
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Entity(Base):
    """Legal entity / branch under a client. Hierarchy supports consolidation (F-030)."""
    __tablename__ = "entities"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("entities.id"))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30), default="primary")  # primary | branch | subsidiary
    pan: Mapped[str | None] = mapped_column(String(10))
    gstin: Mapped[str | None] = mapped_column(String(15))
    tan: Mapped[str | None] = mapped_column(String(10))


class Engagement(Base):
    __tablename__ = "engagements"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    engagement_type: Mapped[str] = mapped_column(String(40), default="income_tax")  # income_tax | gst | tds | audit
    jurisdiction: Mapped[str] = mapped_column(String(8), default="IN")
    financial_year: Mapped[str] = mapped_column(String(9))  # e.g. "2025-26"
    tax_law: Mapped[str] = mapped_column(String(16), default="ITA1961")  # ITA1961 | ITA2025
    status: Mapped[str] = mapped_column(String(20), default="open")
    prior_engagement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # roll-forward (F-026)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- documents

class Document(Base):
    __tablename__ = "documents"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    original_filename: Mapped[str] = mapped_column(String(400))
    generated_name: Mapped[str | None] = mapped_column(String(400))  # F-014
    storage_key: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    mime: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(20), default="upload")  # upload|portal|mobile|share|email|drive|outlook|demo
    # uploaded -> scanning -> rejected | processing -> ready | needs_review | failed
    status: Mapped[str] = mapped_column(String(20), default="uploaded")
    error: Mapped[str | None] = mapped_column(Text)
    doc_type: Mapped[str | None] = mapped_column(String(40))
    doc_type_confidence: Mapped[float | None] = mapped_column(Float)
    page_count: Mapped[int | None] = mapped_column(Integer)
    duplicate_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))  # F-013
    version_of: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    language: Mapped[str | None] = mapped_column(String(10))  # F-016
    quality_flags: Mapped[list] = mapped_column(JSONB, default=list)  # AI-09
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class UploadSession(Base):
    """Resumable upload (F-003): the file arrives in encrypted chunks; `received` is the resume offset."""
    __tablename__ = "upload_sessions"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(400))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    received: Mapped[int] = mapped_column(BigInteger, default=0)
    chunks: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(20), default="upload")
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | complete | aborted
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class Page(Base):
    __tablename__ = "pages"
    __table_args__ = (UniqueConstraint("document_id", "page_no"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_no: Mapped[int] = mapped_column(Integer)  # 1-based
    width: Mapped[float] = mapped_column(Float)
    height: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text, default="")
    words: Mapped[list] = mapped_column(JSONB, default=list)  # [[x0,y0,x1,y1,"word"], ...] for provenance
    ocr: Mapped[bool] = mapped_column(Boolean, default=False)


class ExtractedField(Base):
    __tablename__ = "extracted_fields"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    field_key: Mapped[str] = mapped_column(String(80))
    data_type: Mapped[str] = mapped_column(String(20))  # money | date | text | id
    value_text: Mapped[str | None] = mapped_column(Text)
    value_paise: Mapped[int | None] = mapped_column(BigInteger)
    value_date: Mapped[date | None] = mapped_column(Date)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    critical: Mapped[bool] = mapped_column(Boolean, default=False)
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list | None] = mapped_column(JSONB)  # [x0,y0,x1,y1] in PDF points
    snippet: Mapped[str | None] = mapped_column(Text)
    extractor: Mapped[str] = mapped_column(String(40))
    parser_version: Mapped[str] = mapped_column(String(20))
    # auto | needs_review | confirmed | corrected | rejected
    status: Mapped[str] = mapped_column(String(20), default="auto")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Transaction(Base):
    """Canonical financial row from any source (bank, ledger, AIS, 26AS, GSTR-2B, purchase register)."""
    __tablename__ = "transactions"
    __table_args__ = (Index("ix_txn_eng_kind", "engagement_id", "source_kind"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    source_kind: Mapped[str] = mapped_column(String(20))  # bank | ledger | ais | tis | 26as | gstr2b | purchase | form16
    row_index: Mapped[int] = mapped_column(Integer)
    txn_date: Mapped[date | None] = mapped_column(Date)
    description: Mapped[str] = mapped_column(Text, default="")
    amount_paise: Mapped[int] = mapped_column(BigInteger)  # always positive; direction gives sign
    direction: Mapped[str] = mapped_column(String(2))  # dr | cr
    balance_paise: Mapped[int | None] = mapped_column(BigInteger)
    counterparty: Mapped[str | None] = mapped_column(String(300))
    reference: Mapped[str | None] = mapped_column(String(120))
    tax_id: Mapped[str | None] = mapped_column(String(20))  # TAN / GSTIN / PAN of counterparty
    section: Mapped[str | None] = mapped_column(String(20))  # e.g. TDS 194J or AIS info code
    tax_paise: Mapped[int | None] = mapped_column(BigInteger)  # TDS / GST amount
    account_code: Mapped[str | None] = mapped_column(String(60))  # ledger account; AI coding suggestions (F-035)
    extra: Mapped[dict] = mapped_column(JSONB, default=dict)
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list | None] = mapped_column(JSONB)
    parser_version: Mapped[str] = mapped_column(String(20))
    superseded: Mapped[bool] = mapped_column(Boolean, default=False)  # duplicate/revised docs (F-013)


# ---------------------------------------------------------------- reconciliation & workpapers

class RulePack(Base):
    """Versioned jurisdiction/tax-year rules. Global (not tenant-scoped); SME-approved (R-01)."""
    __tablename__ = "rule_packs"
    __table_args__ = (UniqueConstraint("code", "version"),)
    id: Mapped[uuid.UUID] = pk()
    code: Mapped[str] = mapped_column(String(60))  # e.g. IN-ITA1961-FY2025-26
    jurisdiction: Mapped[str] = mapped_column(String(8))
    tax_year: Mapped[str] = mapped_column(String(9))
    version: Mapped[str] = mapped_column(String(20))
    content: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved | retired
    approved_by: Mapped[str | None] = mapped_column(String(200))


class ReconRun(Base):
    __tablename__ = "recon_runs"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # bank_vs_books | ais_vs_books | 26as_vs_books | gstr2b_vs_books
    rule_pack: Mapped[str] = mapped_column(String(80))
    engine_version: Mapped[str] = mapped_column(String(20))
    input_hash: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict] = mapped_column(JSONB, default=dict)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="done")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class Match(Base):
    __tablename__ = "matches"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("recon_runs.id", ondelete="CASCADE"), index=True)
    left_txn_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    right_txn_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    match_type: Mapped[str] = mapped_column(String(20))  # exact | tolerance | manual
    diff_paise: Mapped[int] = mapped_column(BigInteger, default=0)
    date_diff_days: Mapped[int] = mapped_column(Integer, default=0)


class ReconException(Base):
    __tablename__ = "exceptions"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("recon_runs.id", ondelete="CASCADE"), index=True)
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    stable_key: Mapped[str] = mapped_column(String(64))  # deterministic id across reruns (T-004)
    kind: Mapped[str] = mapped_column(String(40))  # missing_in_books | missing_in_source | amount_mismatch | ambiguous_match | duplicate ...
    severity: Mapped[str] = mapped_column(String(10), default="medium")  # low | medium | high | critical
    amount_paise: Mapped[int] = mapped_column(BigInteger, default=0)
    left_txn_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    right_txn_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    candidates: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | resolved | waived
    disposition: Mapped[str | None] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(Text)
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    due_date: Mapped[date | None] = mapped_column(Date)
    ai_explanation: Mapped[dict | None] = mapped_column(JSONB)  # AI-04, always a draft
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()


class Workpaper(Base):
    __tablename__ = "workpapers"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"), index=True)
    template_code: Mapped[str] = mapped_column(String(80))
    template_version: Mapped[str] = mapped_column(String(20))
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | in_review | approved
    xlsx_key: Mapped[str | None] = mapped_column(String(300))
    binder_key: Mapped[str | None] = mapped_column(String(300))
    manifest: Mapped[dict] = mapped_column(JSONB, default=dict)  # frozen versions for reproducibility (F-058)
    prepared_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- collaboration

class ChecklistItem(Base):
    __tablename__ = "checklist_items"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(60))  # expected doc_type
    label: Mapped[str] = mapped_column(String(200))
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="missing")  # missing | received | waived
    waived_reason: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    visible_to_client: Mapped[bool] = mapped_column(Boolean, default=True)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    title: Mapped[str] = mapped_column(String(300))
    ref_type: Mapped[str | None] = mapped_column(String(30))
    ref_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="open")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class Comment(Base):
    __tablename__ = "comments"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    ref_type: Mapped[str] = mapped_column(String(30))  # field | exception | workpaper | document | transaction
    ref_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    ref_version: Mapped[str | None] = mapped_column(String(40))
    document_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    page_no: Mapped[int | None] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    mentions: Mapped[list] = mapped_column(JSONB, default=list)
    author_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class OutboxMessage(Base):
    """Every outbound message needs explicit human approval before sending (F-043)."""
    __tablename__ = "outbox_messages"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    channel: Mapped[str] = mapped_column(String(20))  # email | push | whatsapp | sms
    recipient: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str | None] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | approved | sent | failed
    drafted_by_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()


class ShareLink(Base):
    __tablename__ = "share_links"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[dict] = mapped_column(JSONB)  # {"type": "exception_summary", "engagement_id": ...}
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- platform

class AuditEvent(Base):
    """Append-only (UPDATE/DELETE revoked from the app role) (F-040)."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    action: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    before: Mapped[dict | None] = mapped_column(JSONB)
    after: Mapped[dict | None] = mapped_column(JSONB)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)
    at: Mapped[datetime] = created()


class JobRun(Base):
    """Idempotent background work (F-054): one row per idempotency key."""
    __tablename__ = "job_runs"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    kind: Mapped[str] = mapped_column(String(40))
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | done | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class UsageEvent(Base):
    __tablename__ = "usage_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    firm_id: Mapped[uuid.UUID] = firm_fk()
    kind: Mapped[str] = mapped_column(String(30))  # page_processed | ai_call | workpaper_export
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    cost_micros: Mapped[int] = mapped_column(BigInteger, default=0)  # provider cost, USD micros
    credits: Mapped[int] = mapped_column(Integer, default=0)
    ref: Mapped[dict] = mapped_column(JSONB, default=dict)
    at: Mapped[datetime] = created()


class AnalyticsEvent(Base):
    """Privacy-safe product events (F-064). No document content or identifiers in props."""
    __tablename__ = "analytics_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    firm_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    anon_id: Mapped[str | None] = mapped_column(String(64))
    event: Mapped[str] = mapped_column(String(60))
    props: Mapped[dict] = mapped_column(JSONB, default=dict)
    at: Mapped[datetime] = created()


# Tables with a firm_id column get row-level security automatically, except these
# (analytics allows anonymous pre-signup events; firms has its own policy;
# auth_sessions is looked up by token hash before any firm context exists).
RLS_EXEMPT = {"analytics_events", "firms", "auth_sessions"}


def tenant_tables() -> list[str]:
    """Every table with a non-null firm_id, across all feature modules' models."""
    from taxai.registry import import_all_models
    import_all_models()
    return sorted(
        name for name, t in Base.metadata.tables.items()
        if "firm_id" in t.c and name not in RLS_EXEMPT
    )
