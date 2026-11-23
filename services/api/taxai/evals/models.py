"""Eval runs (F-057). Global, not tenant data: gold sets are synthetic and shared by all firms,
like rule packs, so this table has no firm_id (and therefore no row-level security)."""
import uuid
from datetime import datetime

from sqlalchemy import Boolean, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, pk


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[uuid.UUID] = pk()
    pack: Mapped[str] = mapped_column(String(120), index=True)
    engine_version: Mapped[str] = mapped_column(String(20))
    ai_route: Mapped[str] = mapped_column(String(40), default="")
    metrics: Mapped[dict] = mapped_column(JSONB, default=dict)
    breakdown: Mapped[dict] = mapped_column(JSONB, default=dict)   # by_language, by_doc_type, per_document
    thresholds: Mapped[dict] = mapped_column(JSONB, default=dict)
    failures: Mapped[list] = mapped_column(JSONB, default=list)
    regressions: Mapped[list] = mapped_column(JSONB, default=list)
    baseline_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    triggered_by: Mapped[str] = mapped_column(String(80), default="cli")
    created_at: Mapped[datetime] = created()
