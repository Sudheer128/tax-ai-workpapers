import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from taxai.models import Base, created, firm_fk, pk


class BillingAccount(Base):
    __tablename__ = "billing_accounts"
    __table_args__ = (UniqueConstraint("firm_id"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    plan_code: Mapped[str] = mapped_column(String(30), default="trial")
    status: Mapped[str] = mapped_column(String(20), default="active")
    plan_changed_at: Mapped[datetime] = created()


class CreditGrant(Base):
    """Extra credits (purchased pack, referral reward, goodwill). Valid in the period granted."""
    __tablename__ = "credit_grants"
    __table_args__ = (UniqueConstraint("firm_id", "source", "source_ref"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    credits: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(30))  # purchase | referral | goodwill
    source_ref: Mapped[str] = mapped_column(String(120))  # idempotency (payment id, attribution id)
    at: Mapped[datetime] = created()


class Payment(Base):
    """Razorpay order / payment for a plan or credit pack."""
    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("provider_order_id"),)
    id: Mapped[uuid.UUID] = pk()
    firm_id: Mapped[uuid.UUID] = firm_fk()
    item_type: Mapped[str] = mapped_column(String(10))  # plan | pack
    item_code: Mapped[str] = mapped_column(String(30))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    provider: Mapped[str] = mapped_column(String(20), default="razorpay")
    provider_order_id: Mapped[str] = mapped_column(String(64))
    provider_payment_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="created")  # created | paid | failed
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = created()
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
