"""Checklist seeding and status reconciliation (F-007).

Status rules:
- `received`: a processed (ready / needs_review) document of the item's doc_type exists, or a client
  uploaded a document against this item through the portal, or staff marked it received manually.
- `waived`: staff waived it with a reason (required).
- `missing`: everything else. A received item whose document was rejected / deleted goes back to missing.
"""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.checklist import templates
from taxai.checklist.models import ChecklistMeta
from taxai.models import ChecklistItem, Client, Document, Engagement

PROCESSED = ("ready", "needs_review")


def seed(db: Session, engagement: Engagement, actor_id: uuid.UUID | None = None) -> list[ChecklistItem]:
    """Create checklist items from the matching template. Idempotent: never duplicates items."""
    existing = list(db.scalars(select(ChecklistItem).where(ChecklistItem.engagement_id == engagement.id)))
    if existing:
        return existing
    client = db.get(Client, engagement.client_id)
    try:
        items = templates.for_engagement(engagement.engagement_type, engagement.financial_year, engagement.tax_law,
                                         client_type=client.client_type if client else None)
    except ValueError:
        return []  # engagement type without a template: staff add items manually
    rows = [ChecklistItem(firm_id=engagement.firm_id, engagement_id=engagement.id, code=i["code"], label=i["label"],
                          required=i["required"]) for i in items]
    db.add_all(rows)
    db.add(ChecklistMeta(firm_id=engagement.firm_id, engagement_id=engagement.id,
                         template_code=items[0]["template_code"], template_version=items[0]["template_version"]))
    db.flush()
    audit.record(db, engagement.firm_id, actor_id, "checklist.seeded", "engagement", engagement.id,
                 after={"template_code": items[0]["template_code"], "template_version": items[0]["template_version"],
                        "items": len(rows)})
    return rows


def _portal_links(db: Session, engagement_id: uuid.UUID) -> dict[uuid.UUID, list[uuid.UUID]]:
    from taxai.portal.models import PortalUpload
    out: dict[uuid.UUID, list[uuid.UUID]] = {}
    for pu in db.scalars(select(PortalUpload).where(PortalUpload.engagement_id == engagement_id,
                                                     PortalUpload.checklist_item_id.is_not(None))
                         .order_by(PortalUpload.created_at)):
        out.setdefault(pu.checklist_item_id, []).append(pu.document_id)
    return out


def refresh(db: Session, engagement_id: uuid.UUID) -> list[ChecklistItem]:
    """Recompute received/missing from the engagement's documents. Waived items stay waived unless a document arrives."""
    items = list(db.scalars(select(ChecklistItem).where(ChecklistItem.engagement_id == engagement_id)
                            .order_by(ChecklistItem.required.desc(), ChecklistItem.label)))
    if not items:
        return items
    docs = {d.id: d for d in db.scalars(select(Document).where(Document.engagement_id == engagement_id))}
    usable = {i for i, d in docs.items() if d.status in PROCESSED}
    by_type: dict[str, list[uuid.UUID]] = {}
    for d in sorted(docs.values(), key=lambda d: d.created_at):
        if d.id in usable and d.doc_type:
            by_type.setdefault(d.doc_type, []).append(d.id)
    links = _portal_links(db, engagement_id)
    for it in items:
        if it.status == "received" and (it.document_id is None or it.document_id in usable):
            continue  # manually received, or its document is still valid
        candidates = [x for x in links.get(it.id, []) if x in usable] + by_type.get(it.code, [])
        before = {"status": it.status, "document_id": it.document_id}
        if candidates:
            it.status, it.document_id, it.waived_reason = "received", candidates[0], None
        elif it.status == "received":
            it.status, it.document_id = "missing", None  # its document was rejected or deleted
        if before != {"status": it.status, "document_id": it.document_id}:
            audit.record(db, it.firm_id, None, "checklist.item_auto_updated", "checklist_item", it.id,
                         before=before, after={"status": it.status, "document_id": it.document_id})
    db.flush()
    return items


def meta(db: Session, engagement_id: uuid.UUID) -> ChecklistMeta | None:
    return db.scalar(select(ChecklistMeta).where(ChecklistMeta.engagement_id == engagement_id))


def item_out(it: ChecklistItem, m: ChecklistMeta | None = None) -> dict:
    return {"id": str(it.id), "engagement_id": str(it.engagement_id), "code": it.code, "label": it.label,
            "required": it.required, "status": it.status, "waived_reason": it.waived_reason,
            "document_id": str(it.document_id) if it.document_id else None,
            "visible_to_client": it.visible_to_client,
            "template_code": m.template_code if m else None, "template_version": m.template_version if m else None}


def summary(items: list[ChecklistItem]) -> dict:
    out = {"missing": 0, "received": 0, "waived": 0, "required_missing": 0}
    for it in items:
        out[it.status] = out.get(it.status, 0) + 1
        if it.status == "missing" and it.required:
            out["required_missing"] += 1
    return out
