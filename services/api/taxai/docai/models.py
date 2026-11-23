"""DOCAI-B tables. Both are tenant-scoped (firm_id -> row-level security)."""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk, utcnow


class DocInsight(Base):
    """Per-document analysis detail behind the summary columns on `documents`."""
    __tablename__ = "docai_insights"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"),
                                                   unique=True, index=True)
    language: Mapped[dict] = mapped_column(JSONB, default=dict)         # scripts, primary_script, mixed
    ocr: Mapped[dict] = mapped_column(JSONB, default=dict)              # {engine, pages[], unavailable[]}
    quality: Mapped[list] = mapped_column(JSONB, default=list)          # [{code,page_no,reason,needs_review,metric}]
    own_flags: Mapped[list] = mapped_column(JSONB, default=list)        # strings this module put in quality_flags
    classification: Mapped[dict] = mapped_column(JSONB, default=dict)   # scores, method, ai
    page_classes: Mapped[list] = mapped_column(JSONB, default=list)     # [{page_no, doc_type, confidence}]
    period: Mapped[dict | None] = mapped_column(JSONB)                  # {start, end, key}
    minhash: Mapped[list] = mapped_column(JSONB, default=list)
    identifiers: Mapped[list] = mapped_column(JSONB, default=list)      # salted hashes of account no./PAN/GSTIN/TAN
    similar: Mapped[list] = mapped_column(JSONB, default=list)          # [{document_id, relation, similarity}]
    pdf: Mapped[dict] = mapped_column(JSONB, default=dict)              # metadata, eof_count, is_incremental
    extraction: Mapped[dict] = mapped_column(JSONB, default=dict)       # {asked[], notes{field_key: why null}}
    routing: Mapped[dict] = mapped_column(JSONB, default=dict)          # {threshold, reasons{field_id: [..]}, held}
    engine_version: Mapped[str] = mapped_column(String(20), default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class DocAnomaly(Base):
    """F-017 / AI-10 informational hint. Never a determination; severity is always 'info'."""
    __tablename__ = "docai_anomalies"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"),
                                                   index=True)
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    code: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10), default="info")
    message: Mapped[str] = mapped_column(Text)
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list | None] = mapped_column(JSONB)
    field_keys: Mapped[list] = mapped_column(JSONB, default=list)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    engine_version: Mapped[str] = mapped_column(String(20), default="")
    created_at: Mapped[datetime] = created()
