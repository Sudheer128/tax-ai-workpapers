import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk


class DemoSession(Base):
    """Progress of one anonymous trial through the 3 steps: upload -> analyze -> download."""
    __tablename__ = "demo_sessions"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    engagement_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("engagements.id", ondelete="CASCADE"), index=True)
    anon_id: Mapped[str | None] = mapped_column(String(64))
    steps: Mapped[dict] = mapped_column(JSONB, default=dict)
    workpaper_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    started_at: Mapped[datetime] = created()
