"""Copilot tables: AI drafts that need human review. All tenant-scoped (RLS via firm_id)."""
import uuid
from datetime import datetime

from sqlalchemy import DDL, BigInteger, DateTime, Float, ForeignKey, Integer, String, Text, event
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, Page, created, firm_fk, pk

# Full-text search index for engagement-scoped retrieval (F-031). Expression index on the core
# `pages` table; created by schema bootstrap alongside it.
event.listen(Page.__table__, "after_create", DDL(
    "CREATE INDEX IF NOT EXISTS ix_pages_fts_english ON pages USING gin (to_tsvector('english', text))"))


class CodingSuggestion(Base):
    """F-035: AI account-code suggestion for one transaction. Never posted until a reviewer approves."""
    __tablename__ = "coding_suggestions"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"),
                                                     index=True)
    txn_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="CASCADE"),
                                              index=True)
    suggested_code: Mapped[str] = mapped_column(String(60))
    confidence: Mapped[float] = mapped_column(Float)
    reason: Mapped[str] = mapped_column(Text)
    amount_paise: Mapped[int] = mapped_column(BigInteger)  # copy for display only; never written back
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | approved | corrected | rejected
    final_code: Mapped[str | None] = mapped_column(String(60))
    examples_used: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str] = mapped_column(String(80), default="")
    route: Mapped[str] = mapped_column(String(20), default="")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class ReviewMemo(Base):
    """F-034 / AI-08: review memo draft. Always unapproved until a reviewer signs off outside the AI."""
    __tablename__ = "review_memos"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"),
                                                     index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    content: Mapped[dict] = mapped_column(JSONB, default=dict)
    model: Mapped[str] = mapped_column(String(80), default="")
    route: Mapped[str] = mapped_column(String(20), default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()
