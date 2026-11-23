import uuid
from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk, utcnow


class DeviceToken(Base):
    """Expo push token registered by the mobile app for one user in one firm."""
    __tablename__ = "device_tokens"
    __table_args__ = (UniqueConstraint("firm_id", "user_id", "token"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    token: Mapped[str] = mapped_column(String(200))
    platform: Mapped[str] = mapped_column(String(10))  # ios | android | web
    created_at: Mapped[datetime] = created()
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutboxDelivery(Base):
    """One send attempt for an approved outbox message (provider reference or error)."""
    __tablename__ = "outbox_deliveries"
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20))  # sent | failed
    provider_ref: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = created()
