"""Client request portal (F-006): staff request documents against checklist items; client users see only
their own client's requests and the documents they uploaded, and upload through the shared intake."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from taxai import audit
from taxai.checklist import service as checklist
from taxai.config import get_settings
from taxai.deps import Ctx, ctx
from taxai.documents.api import doc_out, ingest
from taxai.documents.scanning import ScanError
from taxai.hooks import fire
from taxai.models import ChecklistItem, Document, Membership, User
from taxai.portal.models import PortalRequest, PortalUpload
from taxai.tenancy.service import get_engagement

router = APIRouter(prefix="/portal", tags=["portal"])


class RequestIn(BaseModel):
    engagement_id: uuid.UUID
    title: str = Field(min_length=1, max_length=300)
    checklist_item_ids: list[uuid.UUID] = Field(min_length=1)
    message: str | None = Field(default=None, max_length=5000)
    due_date: date | None = None
    notify_client: bool = True  # creates an email DRAFT in the outbox; a person must approve it


def _items(c: Ctx, r: PortalRequest) -> list[ChecklistItem]:
    ids = [uuid.UUID(i) for i in r.checklist_item_ids]
    return list(c.db.scalars(select(ChecklistItem).where(ChecklistItem.id.in_(ids)))) if ids else []


def _uploads(c: Ctx, r: PortalRequest) -> list[tuple[PortalUpload, Document]]:
    return list(c.db.execute(select(PortalUpload, Document).join(Document, Document.id == PortalUpload.document_id)
                             .where(PortalUpload.request_id == r.id).order_by(PortalUpload.created_at)).all())


def _status(c: Ctx, r: PortalRequest, items: list[ChecklistItem]) -> str:
    if r.status == "closed":
        return "closed"
    done = items and all(i.status in ("received", "waived") for i in items)
    r.status = "fulfilled" if done else "open"
    return r.status


def request_out(c: Ctx, r: PortalRequest, detail: bool = False) -> dict:
    checklist.refresh(c.db, r.engagement_id)
    items = _items(c, r)
    out = {"id": str(r.id), "engagement_id": str(r.engagement_id), "title": r.title, "message": r.message,
           "status": _status(c, r, items), "due_date": r.due_date.isoformat() if r.due_date else None,
           "created_at": r.created_at.isoformat(),
           "items": [{"id": str(i.id), "code": i.code, "label": i.label, "required": i.required, "status": i.status}
                     for i in items]}
    if detail:
        out["documents"] = [{**_client_doc(d), "checklist_item_id": str(pu.checklist_item_id) if pu.checklist_item_id else None}
                            for pu, d in _uploads(c, r)]
    return out


def _client_doc(d: Document) -> dict:
    return {"id": str(d.id),"original_filename": d.original_filename, "status": d.status,
            "size_bytes": d.size_bytes, "created_at": d.created_at.isoformat()}


def _get(c: Ctx, request_id: uuid.UUID) -> PortalRequest:
    r = c.db.get(PortalRequest, request_id)
    if not r or (c.role == "client" and r.client_id != c.client_id):
        raise HTTPException(404, "request not found")
    get_engagement(c, r.engagement_id)
    return r


@router.post("/requests", status_code=201)
def create_request(body: RequestIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, body.engagement_id)
    items = list(c.db.scalars(select(ChecklistItem).where(ChecklistItem.id.in_(body.checklist_item_ids))))
    if len(items) != len(set(body.checklist_item_ids)) or any(i.engagement_id != e.id for i in items):
        raise HTTPException(422, "checklist items must belong to this engagement")
    for i in items:
        i.visible_to_client = True
    r = PortalRequest(firm_id=c.firm_id, engagement_id=e.id, client_id=e.client_id, title=body.title,
                      message=body.message, checklist_item_ids=[str(i.id) for i in items], due_date=body.due_date,
                      created_by=c.user_id)
    c.db.add(r)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "portal.request_created", "portal_request", r.id,
                 after={"engagement_id": e.id, "items": r.checklist_item_ids})
    drafts = []
    if body.notify_client:
        from taxai.messaging.service import draft
        web = get_settings().web_origin
        lines = "\n".join(f"- {i.label}" for i in items)
        for u in c.db.scalars(select(User).join(Membership, Membership.user_id == User.id)
                              .where(Membership.role == "client", Membership.client_id == e.client_id)):
            m = draft(c.db, c.firm_id, c.user_id, channel="email", recipient=u.email, engagement_id=e.id,
                      subject=f"Documents requested: {body.title}",
                      body=f"{body.message or 'Please upload the following documents:'}\n\n{lines}\n\n"
                           f"Upload securely at {web}/app/portal (sign in with this email address)")
            drafts.append(str(m.id))
    return {**request_out(c, r), "outbox_drafts": drafts}


@router.get("/requests")
def list_requests(engagement_id: uuid.UUID | None = None, status: str | None = None, c: Ctx = Depends(ctx)):
    if not (c.can("read") or c.can("client_portal")):
        raise HTTPException(403, "not allowed")
    q = select(PortalRequest).order_by(PortalRequest.created_at.desc())
    if c.role == "client":
        q = q.where(PortalRequest.client_id == c.client_id)
    if engagement_id:
        get_engagement(c, engagement_id)
        q = q.where(PortalRequest.engagement_id == engagement_id)
    out = [request_out(c, r) for r in c.db.scalars(q)]
    return [r for r in out if not status or r["status"] == status]


@router.get("/requests/{request_id}")
def read_request(request_id: uuid.UUID, c: Ctx = Depends(ctx)):
    return request_out(c, _get(c, request_id), detail=True)


@router.post("/requests/{request_id}/upload")
async def portal_upload(request_id: uuid.UUID, files: list[UploadFile] = File(...),
                        checklist_item_id: uuid.UUID | None = Form(None), c: Ctx = Depends(ctx)):
    if not (c.can("client_portal") or c.can("write")):
        raise HTTPException(403, "not allowed to upload")
    r = _get(c, request_id)
    if r.status == "closed":
        raise HTTPException(409, "this request is closed")
    if checklist_item_id and str(checklist_item_id) not in r.checklist_item_ids:
        raise HTTPException(422, "checklist item is not part of this request")
    fire("before_upload", c, r.engagement_id, len(files))  # plan limits / demo guard
    limit = get_settings().max_upload_mb * 1024 * 1024
    results = []
    for f in files:
        data = await f.read(limit + 1)
        name = f.filename or "upload"
        try:
            with c.db.begin_nested():
                d = ingest(c, r.engagement_id, name, data, "portal")
                c.db.add(PortalUpload(firm_id=c.firm_id, request_id=r.id, engagement_id=r.engagement_id,
                                      document_id=d.id, checklist_item_id=checklist_item_id, uploaded_by=c.user_id))
            results.append({"filename": name, "ok": True,
                            "document": _client_doc(d) if c.role == "client" else doc_out(d)})
        except ScanError as e:
            results.append({"filename": name, "ok": False, "error": str(e)})
    audit.record(c.db, c.firm_id, c.user_id, "portal.uploaded", "portal_request", r.id,
                 after={"files": len(files), "ok": sum(1 for x in results if x["ok"])})
    return {"results": results}


@router.post("/requests/{request_id}/close")
def close_request(request_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("write")
    r = _get(c, request_id)
    r.status = "closed"
    audit.record(c.db, c.firm_id, c.user_id, "portal.request_closed", "portal_request", r.id)
    return request_out(c, r)


@router.get("/documents")
def my_documents(c: Ctx = Depends(ctx)):
    """A client user's own portal uploads."""
    c.require("client_portal")
    q = (select(PortalUpload, Document).join(Document, Document.id == PortalUpload.document_id)
         .join(PortalRequest, PortalRequest.id == PortalUpload.request_id)
         .where(PortalUpload.uploaded_by == c.user_id).order_by(PortalUpload.created_at))
    if c.role == "client":
        q = q.where(PortalRequest.client_id == c.client_id)
    rows = c.db.execute(q).all()
    return [{**_client_doc(d), "request_id": str(pu.request_id)} for pu, d in rows]
