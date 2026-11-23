"""Resolve what a task or comment points at, so it is tied to the exact document, page and version (F-042)."""
import hashlib
import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy.orm import Session

from taxai.models import (
    ChecklistItem, Document, Engagement, ExtractedField, ReconException, Task, Transaction, Workpaper,
)

REF_TYPES = ("engagement", "document", "field", "transaction", "exception", "workpaper", "checklist_item", "task", "comment")


@dataclass
class Ref:
    ref_type: str
    ref_id: uuid.UUID
    engagement_id: uuid.UUID
    document_id: uuid.UUID | None = None
    page_no: int | None = None
    version: str | None = None
    page_count: int | None = None


def _h(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


def resolve(db: Session, ref_type: str, ref_id: uuid.UUID) -> Ref:
    if ref_type not in REF_TYPES:
        raise HTTPException(422, f"ref_type must be one of {', '.join(REF_TYPES)}")
    nf = HTTPException(404, f"{ref_type} not found")
    if ref_type == "engagement":
        e = db.get(Engagement, ref_id)
        if not e:
            raise nf
        return Ref(ref_type, ref_id, e.id)
    if ref_type == "document":
        d = db.get(Document, ref_id)
        if not d:
            raise nf
        return Ref(ref_type, ref_id, d.engagement_id, d.id, None, f"sha256:{d.sha256[:16]}", d.page_count)
    if ref_type == "field":
        f = db.get(ExtractedField, ref_id)
        if not f:
            raise nf
        d = db.get(Document, f.document_id)
        return Ref(ref_type, ref_id, d.engagement_id, d.id, f.page_no,
                   f"{f.parser_version}:{_h(f.value_text, f.value_paise, f.value_date, f.status)}", d.page_count)
    if ref_type == "transaction":
        t = db.get(Transaction, ref_id)
        if not t:
            raise nf
        d = db.get(Document, t.document_id)
        return Ref(ref_type, ref_id, t.engagement_id, t.document_id, t.page_no,
                   f"{t.parser_version}:{_h(t.amount_paise, t.direction, t.txn_date, t.account_code)}",
                   d.page_count if d else None)
    if ref_type == "exception":
        x = db.get(ReconException, ref_id)
        if not x:
            raise nf
        return Ref(ref_type, ref_id, x.engagement_id, None, None, f"run:{x.run_id}")
    if ref_type == "workpaper":
        w = db.get(Workpaper, ref_id)
        if not w:
            raise nf
        return Ref(ref_type, ref_id, w.engagement_id, None, None, f"v{w.version}")
    if ref_type == "checklist_item":
        it = db.get(ChecklistItem, ref_id)
        if not it:
            raise nf
        return Ref(ref_type, ref_id, it.engagement_id, it.document_id)
    if ref_type == "task":
        t = db.get(Task, ref_id)
        if not t:
            raise nf
        return Ref(ref_type, ref_id, t.engagement_id)
    from taxai.models import Comment
    cm = db.get(Comment, ref_id)
    if not cm:
        raise nf
    return Ref(ref_type, ref_id, cm.engagement_id, cm.document_id, cm.page_no, cm.ref_version)
