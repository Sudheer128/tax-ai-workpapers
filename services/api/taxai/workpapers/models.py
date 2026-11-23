"""Workpaper module tables. Tenant tables carry firm_id (RLS applied automatically)."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk


class WorkpaperReview(Base):
    """Maker-checker trail (F-039): one row per submit / approve / reject."""
    __tablename__ = "wp_reviews"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    workpaper_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("workpapers.id", ondelete="CASCADE"),
                                                    index=True)
    action: Mapped[str] = mapped_column(String(20))  # submitted | approved | rejected
    actor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = created()


class WpNote(Base):
    """Engagement-level workpaper notes. Roll-forward copies them as stale drafts (F-026)."""
    __tablename__ = "wp_notes"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"),
                                                     index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    rolled_from_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class RollForwardItem(Base):
    """A draft carried from the prior engagement (F-026): template choice, account mapping or schedule.
    Stale until a person verifies it against current-year values."""
    __tablename__ = "wp_rollforward_items"
    __table_args__ = (UniqueConstraint("engagement_id", "kind", "key"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"),
                                                     index=True)
    from_engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    kind: Mapped[str] = mapped_column(String(20))  # template | account_mapping | schedule
    key: Mapped[str] = mapped_column(String(200))
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)  # prior-year values (stale)
    current: Mapped[dict | None] = mapped_column(JSONB)  # current-year values captured at verification
    stale: Mapped[bool] = mapped_column(Boolean, default=True)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()


class FirmTemplate(Base):
    """A firm's private template (saved from the NL builder or authored by hand). Usable only by that firm."""
    __tablename__ = "wp_firm_templates"
    __table_args__ = (UniqueConstraint("firm_id", "code", "version"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    code: Mapped[str] = mapped_column(String(60))
    version: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    dsl: Mapped[dict] = mapped_column(JSONB)
    dsl_hash: Mapped[str] = mapped_column(String(64))
    validation: Mapped[dict] = mapped_column(JSONB, default=dict)
    origin: Mapped[str] = mapped_column(String(20), default="manual")  # manual | ai_draft
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class MarketplaceTemplate(Base):
    """Public template catalogue (F-063). Global like rule_packs: holds only DSL (no client data), so it is
    not tenant-scoped; the API shows a firm only published entries and its own submissions.
    Lifecycle: submitted -> published | rejected (reviewed by a curator firm, never the author)."""
    __tablename__ = "wp_marketplace_templates"
    __table_args__ = (UniqueConstraint("code", "version"),)
    id: Mapped[uuid.UUID] = pk()
    code: Mapped[str] = mapped_column(String(60), index=True)
    version: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    dsl: Mapped[dict] = mapped_column(JSONB)
    dsl_hash: Mapped[str] = mapped_column(String(64))
    validation: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="submitted")  # submitted | published | rejected
    author_firm_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    author_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    review_notes: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewer_firm_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()
