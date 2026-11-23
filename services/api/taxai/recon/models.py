"""Recon-owned table: deterministic explanations and details for matches and exceptions.

The core `matches` / `exceptions` tables have no explanation column, so each Match and ReconException gets one
ReconDetail row (ref_type + ref_id). Firm-scoped, so row-level security applies automatically.
"""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk, utcnow


class ReconDetail(Base):
    __tablename__ = "recon_details"
    __table_args__ = (Index("ix_recon_details_ref", "ref_type", "ref_id", unique=True),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    ref_type: Mapped[str] = mapped_column(String(20))  # match | exception
    ref_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    leg: Mapped[str] = mapped_column(String(60))
    explanation: Mapped[str] = mapped_column(Text, default="")  # deterministic text, not AI
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
