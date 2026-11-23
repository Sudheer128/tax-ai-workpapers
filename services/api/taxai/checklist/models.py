import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk


class ChecklistMeta(Base):
    """Which template (code + version) seeded an engagement's checklist (versioning rule 6)."""
    __tablename__ = "checklist_meta"
    __table_args__ = (UniqueConstraint("engagement_id"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"))
    template_code: Mapped[str] = mapped_column(String(120))
    template_version: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = created()
