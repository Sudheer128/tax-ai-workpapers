import uuid
from datetime import datetime

from sqlalchemy import Boolean, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk


class ReferralCode(Base):
    __tablename__ = "referral_codes"
    __table_args__ = (UniqueConstraint("code"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()  # the referrer
    code: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(20), default="firm")  # firm | partner
    label: Mapped[str | None] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = created()


class ReferralAttribution(Base):
    """Attribution events stored in the referrer's tenant. Holds no client data, only event kind and,
    for signups, the referred firm's id (never shown to the referrer)."""
    __tablename__ = "referral_attributions"
    __table_args__ = (UniqueConstraint("code_id", "event", "referred_firm_id"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    code_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    event: Mapped[str] = mapped_column(String(20))  # click | signup
    referred_firm_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    anon_id: Mapped[str | None] = mapped_column(String(64))
    at: Mapped[datetime] = created()
