"""Shared helpers for the INTEG module."""
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from taxai.db import set_context
from taxai.deps import Ctx
from taxai.models import Transaction

IMPORT_PARSER_VERSION = "integ-import/1.0"
TALLY_PARSER_VERSION = "integ-tally/1.0"
ZOHO_PARSER_VERSION = "integ-zoho/1.0"


def now() -> datetime:
    return datetime.now(timezone.utc)


def system_ctx(db: Session, firm_id: uuid.UUID, user_id: uuid.UUID | None = None, role: str = "system") -> Ctx:
    """Context for machine callers (provider webhooks, API clients). `ingest()` only needs db/firm/user."""
    set_context(db, firm_id, user_id)
    return Ctx(db=db, user_id=user_id, firm_id=firm_id, role=role, client_id=None, session_id=None)


def lookup_firm(db: Session, fn: str, token_hash: str) -> uuid.UUID | None:
    """Narrow SECURITY DEFINER lookup (installed by integrations/models.py); returns firm id only."""
    return db.execute(text(f"select firm_id from {fn}(:h)"), {"h": token_hash}).scalar()


def iso(v) -> str | None:
    return v.isoformat() if v is not None else None


def sid(v) -> str | None:
    return str(v) if v is not None else None


def txn_out(t: Transaction) -> dict:
    return {
        "id": str(t.id), "engagement_id": str(t.engagement_id), "entity_id": sid(t.entity_id),
        "document_id": str(t.document_id), "source_kind": t.source_kind, "row_index": t.row_index,
        "txn_date": iso(t.txn_date), "description": t.description, "amount_paise": t.amount_paise,
        "direction": t.direction, "balance_paise": t.balance_paise, "counterparty": t.counterparty,
        "reference": t.reference, "tax_id": t.tax_id, "section": t.section, "tax_paise": t.tax_paise,
        "account_code": t.account_code, "page_no": t.page_no, "bbox": t.bbox, "parser_version": t.parser_version,
        "superseded": t.superseded, "extra": t.extra or {},
    }


def engagement_txns(db: Session, engagement_id: uuid.UUID, include_superseded: bool = False) -> list[Transaction]:
    q = select(Transaction).where(Transaction.engagement_id == engagement_id)
    if not include_superseded:
        q = q.where(Transaction.superseded.is_(False))
    return list(db.scalars(q.order_by(Transaction.document_id, Transaction.row_index, Transaction.id)))


def require_write(c: Ctx) -> None:
    c.require("write")


def bad(status: int, msg: str):
    raise HTTPException(status, msg)
