"""Checklist API (F-007) and the public SEO checklist tool (F-062)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from taxai import audit
from taxai.checklist import service, templates
from taxai.config import get_settings
from taxai.deps import Ctx, ctx, get_db
from taxai.models import ChecklistItem
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["checklist"])


class ItemIn(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    label: str = Field(min_length=1, max_length=200)
    required: bool = True
    visible_to_client: bool = True


class ItemPatch(BaseModel):
    status: str | None = None  # missing | received | waived
    waived_reason: str | None = Field(default=None, max_length=2000)
    label: str | None = Field(default=None, max_length=200)
    required: bool | None = None
    visible_to_client: bool | None = None


@router.get("/engagements/{engagement_id}/checklist")
def list_checklist(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    e = get_engagement(c, engagement_id)
    if not (c.can("read") or c.can("client_portal")):
        raise HTTPException(403, "not allowed")
    items = service.refresh(c.db, e.id)
    if c.role == "client":
        items = [i for i in items if i.visible_to_client]
    m = service.meta(c.db, e.id)
    return [service.item_out(i, m) for i in items]


@router.get("/engagements/{engagement_id}/checklist/summary")
def checklist_summary(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    e = get_engagement(c, engagement_id)
    items = service.refresh(c.db, e.id)
    m = service.meta(c.db, e.id)
    return {**service.summary(items), "template_code": m.template_code if m else None,
            "template_version": m.template_version if m else None}


@router.post("/engagements/{engagement_id}/checklist", status_code=201)
def add_item(engagement_id: uuid.UUID, body: ItemIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    it = ChecklistItem(firm_id=c.firm_id, engagement_id=e.id, **body.model_dump())
    c.db.add(it)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "checklist.item_added", "checklist_item", it.id, after=body.model_dump())
    service.refresh(c.db, e.id)
    return service.item_out(it, service.meta(c.db, e.id))


@router.post("/engagements/{engagement_id}/checklist/seed")
def reseed(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    """Seed from the template if the engagement has no items yet (e.g. created before this module existed)."""
    c.require("write")
    e = get_engagement(c, engagement_id)
    service.seed(c.db, e, c.user_id)
    m = service.meta(c.db, e.id)
    return [service.item_out(i, m) for i in service.refresh(c.db, e.id)]


@router.patch("/checklist/{item_id}")
def patch_item(item_id: uuid.UUID, body: ItemPatch, c: Ctx = Depends(ctx)):
    c.require("write")
    it = c.db.get(ChecklistItem, item_id)
    if not it:
        raise HTTPException(404, "checklist item not found")
    get_engagement(c, it.engagement_id)
    before = service.item_out(it)
    if body.status is not None:
        if body.status not in ("missing", "received", "waived"):
            raise HTTPException(422, "status must be missing, received or waived")
        if body.status == "waived":
            if not (body.waived_reason or "").strip():
                raise HTTPException(422, "a reason is required to waive a checklist item")
            it.waived_reason = body.waived_reason.strip()
        else:
            it.waived_reason = None
        if body.status != "received":
            it.document_id = None
        it.status = body.status
    for k in ("label", "required", "visible_to_client"):
        if getattr(body, k) is not None:
            setattr(it, k, getattr(body, k))
    audit.record(c.db, c.firm_id, c.user_id, "checklist.item_updated", "checklist_item", it.id,
                 before=before, after=service.item_out(it))
    if it.status == "missing":
        service.refresh(c.db, it.engagement_id)  # a matching document still counts
    return service.item_out(it, service.meta(c.db, it.engagement_id))


# ---------------------------------------------------------------- F-062 public tool (no auth, nothing stored but a privacy-safe event)

@router.get("/public/tools/checklist")
def public_checklist(type: str | None = None, fy: str | None = None, client_type: str | None = None,
                     db: Session = Depends(get_db, scope="function")):
    if not type or not fy:
        return {"supported_types": templates.SUPPORTED_TYPES, "template_version": templates.TEMPLATE_VERSION,
                "example": "/v1/public/tools/checklist?type=income_tax_salaried&fy=2025-26"}
    try:
        out = templates.describe(type, fy, client_type)
    except ValueError as e:
        raise HTTPException(422, str(e))
    from taxai.analytics.events import track
    track(db, "checklist_tool_used", {"engagement_type": out["engagement_type"], "tax_law": out["tax_law"]})
    web = get_settings().web_origin
    return {**out, "jurisdiction": "IN",
            "disclaimer": "General guidance for Indian tax engagements; confirm with your CA. Not tax advice.",
            "cta": {"text": "Upload these documents and get an evidenced workpaper in minutes. Try the free demo, no signup.",
                    "demo_url": f"{web}/demo", "signup_url": f"{web}/signup"}}
