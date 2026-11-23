"""Secure multi-file upload, status, retry, download (F-003, F-005)."""
import hashlib
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select

from taxai import audit
from taxai.config import get_settings
from taxai.deps import Ctx, ctx
from taxai.documents.scanning import ScanError, scan
from taxai.hooks import fire
from taxai.jobs import enqueue
from taxai.models import Document, ExtractedField, Page
from taxai.storage import object_key, store
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["documents"])

SOURCES = {"upload", "portal", "mobile", "share", "email", "drive", "outlook", "demo"}


def doc_out(d: Document) -> dict:
    return {
        "id": str(d.id), "engagement_id": str(d.engagement_id), "entity_id": str(d.entity_id) if d.entity_id else None,
        "original_filename": d.original_filename, "generated_name": d.generated_name, "mime": d.mime,
        "size_bytes": d.size_bytes, "source": d.source, "status": d.status, "error": d.error,
        "doc_type": d.doc_type, "doc_type_confidence": d.doc_type_confidence, "page_count": d.page_count,
        "duplicate_of": str(d.duplicate_of) if d.duplicate_of else None,
        "version_of": str(d.version_of) if d.version_of else None, "language": d.language,
        "quality_flags": d.quality_flags or [], "sha256": d.sha256, "created_at": d.created_at.isoformat(),
    }


def get_document(c: Ctx, document_id: uuid.UUID) -> Document:
    d = c.db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "document not found")
    get_engagement(c, d.engagement_id)  # enforces client-role scoping
    return d


def ingest(c: Ctx, engagement_id: uuid.UUID, filename: str, data: bytes, source: str,
           entity_id: uuid.UUID | None = None) -> Document:
    """Shared intake used by upload, portal, mobile, email and cloud connectors."""
    mime, warnings = scan(data, filename)
    sha = hashlib.sha256(data).hexdigest()
    dup = c.db.scalar(select(Document).where(Document.engagement_id == engagement_id, Document.sha256 == sha,
                                             Document.status != "rejected").limit(1))
    key = object_key(c.firm_id, "documents")
    store().put(key, data)
    d = Document(firm_id=c.firm_id, engagement_id=engagement_id, entity_id=entity_id, original_filename=filename[:400],
                 storage_key=key, sha256=sha, mime=mime, size_bytes=len(data), source=source,
                 quality_flags=warnings, created_by=c.user_id)
    if dup:
        # Exact duplicate: kept for the record but never processed/posted until a person resolves it (F-013).
        d.duplicate_of, d.status = dup.id, "duplicate"
    c.db.add(d)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "document.uploaded", "document", d.id,
                 after={"filename": d.original_filename, "sha256": sha, "source": source, "duplicate_of": d.duplicate_of})
    if d.status != "duplicate":
        enqueue(c.db, c.firm_id, "process_document", f"{d.id}:1", {"document_id": str(d.id)})
    return d


@router.post("/engagements/{engagement_id}/documents")
async def upload(engagement_id: uuid.UUID, files: list[UploadFile] = File(...), source: str = Form("upload"),
                 entity_id: uuid.UUID | None = Form(None), c: Ctx = Depends(ctx)):
    if not (c.can("write") or c.can("client_portal")):
        raise HTTPException(403, "not allowed to upload")
    get_engagement(c, engagement_id)
    if source not in SOURCES:
        raise HTTPException(422, "unknown source")
    fire("before_upload", c, engagement_id, len(files))  # usage limits (F-055) may refuse here
    limit = get_settings().max_upload_mb * 1024 * 1024
    results = []
    for f in files:
        data = await f.read(limit + 1)
        name = f.filename or "upload"
        try:
            # Each file is independent: one failure never discards the others (F-005).
            with c.db.begin_nested():
                d = ingest(c, engagement_id, name, data, source, entity_id)
            results.append({"filename": name, "ok": True, "document": doc_out(d)})
        except ScanError as e:
            results.append({"filename": name, "ok": False, "error": str(e)})
    return {"results": results}


@router.get("/engagements/{engagement_id}/documents")
def list_documents(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    get_engagement(c, engagement_id)
    docs = c.db.scalars(select(Document).where(Document.engagement_id == engagement_id).order_by(Document.created_at))
    return [doc_out(d) for d in docs]


@router.get("/documents/{document_id}")
def read_document(document_id: uuid.UUID, c: Ctx = Depends(ctx)):
    d = get_document(c, document_id)
    out = doc_out(d)
    out["field_count"] = c.db.scalar(select(func.count()).select_from(ExtractedField).where(ExtractedField.document_id == d.id))
    out["needs_review_count"] = c.db.scalar(select(func.count()).select_from(ExtractedField).where(
        ExtractedField.document_id == d.id, ExtractedField.status == "needs_review"))
    return out


@router.get("/documents/{document_id}/file")
def download(document_id: uuid.UUID, c: Ctx = Depends(ctx)):
    d = get_document(c, document_id)
    if d.status == "rejected":
        raise HTTPException(410, "rejected documents are not retained")
    audit.record(c.db, c.firm_id, c.user_id, "document.downloaded", "document", d.id)
    return Response(store().get(d.storage_key), media_type=d.mime,
                    headers={"Content-Disposition": f'attachment; filename="{d.generated_name or d.original_filename}"'})


@router.get("/documents/{document_id}/pages")
def list_pages(document_id: uuid.UUID, c: Ctx = Depends(ctx)):
    d = get_document(c, document_id)
    return [{"page_no": p.page_no, "width": p.width, "height": p.height, "ocr": p.ocr}
            for p in c.db.scalars(select(Page).where(Page.document_id == d.id).order_by(Page.page_no))]


@router.get("/documents/{document_id}/pages/{page_no}")
def read_page(document_id: uuid.UUID, page_no: int, c: Ctx = Depends(ctx)):
    d = get_document(c, document_id)
    p = c.db.scalar(select(Page).where(Page.document_id == d.id, Page.page_no == page_no))
    if not p:
        raise HTTPException(404, "page not found")
    return {"page_no": p.page_no, "width": p.width, "height": p.height, "text": p.text, "words": p.words, "ocr": p.ocr}


@router.get("/documents/{document_id}/pages/{page_no}/image")
def page_image(document_id: uuid.UUID, page_no: int, c: Ctx = Depends(ctx)):
    import base64
    from taxai.sandbox import run
    d = get_document(c, document_id)
    data = store().get(d.storage_key)
    if d.mime == "application/pdf":
        out = run("pdf_extract", data, render_pages=[page_no], dpi=110)
        pg = next((p for p in out["pages"] if p["page_no"] == page_no), None)
        if not pg:
            raise HTTPException(404, "page not found")
        return Response(base64.b64decode(pg["png_b64"]), media_type="image/png")
    if d.mime.startswith("image/") and page_no == 1:
        return Response(data, media_type=d.mime)
    raise HTTPException(404, "no page image for this document type")


@router.post("/documents/{document_id}/retry")
def retry(document_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("write")
    d = get_document(c, document_id)
    if d.status not in ("failed", "needs_review", "ready"):
        raise HTTPException(409, f"cannot retry a document in status {d.status}")
    enqueue(c.db, c.firm_id, "process_document", f"{d.id}:retry:{uuid.uuid4().hex[:8]}", {"document_id": str(d.id)})
    d.status = "uploaded"
    audit.record(c.db, c.firm_id, c.user_id, "document.retried", "document", d.id)
    return doc_out(d)


class DocPatch(BaseModel):
    generated_name: str | None = None
    doc_type: str | None = None
    entity_id: uuid.UUID | None = None


@router.patch("/documents/{document_id}")
def patch_document(document_id: uuid.UUID, body: DocPatch, c: Ctx = Depends(ctx)):
    c.require("write")
    d = get_document(c, document_id)
    before = {k: getattr(d, k) for k in body.model_fields_set}
    for k in body.model_fields_set:
        setattr(d, k, getattr(body, k))
    if "doc_type" in body.model_fields_set:
        d.doc_type_confidence = 1.0  # human-set
    audit.record(c.db, c.firm_id, c.user_id, "document.updated", "document", d.id, before=before,
                 after={k: getattr(d, k) for k in body.model_fields_set})
    return doc_out(d)


class DupResolve(BaseModel):
    action: str  # keep_both | discard | supersede (new file replaces the old version)


@router.post("/documents/{document_id}/resolve-duplicate")
def resolve_duplicate(document_id: uuid.UUID, body: DupResolve, c: Ctx = Depends(ctx)):
    c.require("write")
    d = get_document(c, document_id)
    if not d.duplicate_of:
        raise HTTPException(409, "document is not a duplicate")
    if body.action == "discard":
        d.status = "rejected"
        d.error = "discarded duplicate"
        store().delete(d.storage_key)
    elif body.action in ("keep_both", "supersede"):
        if body.action == "supersede":
            d.version_of, d.duplicate_of = d.duplicate_of, None
            fire("document_superseded", c.db, d)
        else:
            d.duplicate_of = None
        d.status = "uploaded"
        enqueue(c.db, c.firm_id, "process_document", f"{d.id}:dup:{body.action}", {"document_id": str(d.id)})
    else:
        raise HTTPException(422, "action must be keep_both, discard or supersede")
    audit.record(c.db, c.firm_id, c.user_id, "document.duplicate_resolved", "document", d.id, after={"action": body.action})
    return doc_out(d)
