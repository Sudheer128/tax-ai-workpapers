"""Secure multi-file upload, status, retry, download (F-003, F-005)."""
import hashlib
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from taxai import audit
from taxai.config import get_settings
from taxai.deps import Ctx, ctx
from taxai.documents import preview
from taxai.documents.scanning import ScanError, scan
from taxai.hooks import fire
from taxai.jobs import enqueue
from taxai.models import Document, ExtractedField, Page, UploadSession
from taxai.storage import object_key, store, upload_chunk_key
from taxai.tenancy.service import get_engagement, require_upload_consent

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
    e = get_engagement(c, engagement_id)
    if source not in SOURCES:
        raise HTTPException(422, "unknown source")
    require_upload_consent(c, e, source)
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


# ---------------------------------------------------------------- resumable upload (F-003, F-005)
# Large files or flaky connections: create a session, PUT chunks at the server's `received` offset, and after a
# dropped connection GET the session to resume from where it stopped. Chunks are stored encrypted; `complete`
# runs the same intake (scan, dedupe, process) as a normal upload.

CHUNK_SIZE = 4 * 1024 * 1024
MAX_CHUNK = 8 * 1024 * 1024


class UploadSessionIn(BaseModel):
    filename: str = Field(min_length=1, max_length=400)
    size_bytes: int = Field(gt=0)
    source: str = "upload"
    entity_id: uuid.UUID | None = None


def session_out(u: UploadSession) -> dict:
    return {"id": str(u.id), "engagement_id": str(u.engagement_id), "filename": u.filename, "size_bytes": u.size_bytes,
            "received": u.received, "chunk_size": CHUNK_SIZE, "status": u.status,
            "document_id": str(u.document_id) if u.document_id else None}


def _session(c: Ctx, upload_id: uuid.UUID, lock: bool = False) -> UploadSession:
    q = select(UploadSession).where(UploadSession.id == upload_id)
    u = c.db.scalar(q.with_for_update() if lock else q)
    if not u:
        raise HTTPException(404, "upload not found")
    get_engagement(c, u.engagement_id)
    return u


def _drop_chunks(u: UploadSession) -> None:
    for n in range(u.chunks):
        store().delete(upload_chunk_key(u.firm_id, u.id, n))


@router.post("/engagements/{engagement_id}/uploads", status_code=201)
def start_upload(engagement_id: uuid.UUID, body: UploadSessionIn, c: Ctx = Depends(ctx)):
    if not (c.can("write") or c.can("client_portal")):
        raise HTTPException(403, "not allowed to upload")
    e = get_engagement(c, engagement_id)
    if body.source not in SOURCES:
        raise HTTPException(422, "unknown source")
    require_upload_consent(c, e, body.source)
    limit_mb = get_settings().max_upload_mb
    if body.size_bytes > limit_mb * 1024 * 1024:
        raise HTTPException(413, f"file larger than {limit_mb} MB")
    fire("before_upload", c, engagement_id, 1)
    u = UploadSession(firm_id=c.firm_id, engagement_id=engagement_id, filename=body.filename, size_bytes=body.size_bytes,
                      source=body.source, entity_id=body.entity_id, created_by=c.user_id)
    c.db.add(u)
    c.db.flush()
    return session_out(u)


@router.get("/uploads/{upload_id}")
def upload_status(upload_id: uuid.UUID, c: Ctx = Depends(ctx)):
    return session_out(_session(c, upload_id))


@router.put("/uploads/{upload_id}/chunk")
async def upload_chunk(upload_id: uuid.UUID, offset: int, request: Request, c: Ctx = Depends(ctx)):
    u = _session(c, upload_id, lock=True)
    if u.status != "open":
        raise HTTPException(409, f"upload is {u.status}")
    if offset != u.received:
        # e.g. a retried chunk that already arrived: the client resumes from `received`
        raise HTTPException(409, {"message": "offset does not match the bytes received", "received": u.received})
    data = await request.body()
    if not data or len(data) > MAX_CHUNK:
        raise HTTPException(422, f"chunk must be 1 byte to {MAX_CHUNK // (1024 * 1024)} MB")
    if u.received + len(data) > u.size_bytes:
        raise HTTPException(422, "chunk goes past the declared file size")
    store().put(upload_chunk_key(u.firm_id, u.id, u.chunks), data)
    u.received += len(data)
    u.chunks += 1
    return session_out(u)


@router.post("/uploads/{upload_id}/complete")
def complete_upload(upload_id: uuid.UUID, c: Ctx = Depends(ctx)):
    u = _session(c, upload_id, lock=True)
    if u.status == "complete" and u.document_id:
        return {"filename": u.filename, "ok": True, "document": doc_out(c.db.get(Document, u.document_id))}
    if u.status != "open":
        raise HTTPException(409, f"upload is {u.status}")
    if u.received != u.size_bytes:
        raise HTTPException(409, {"message": "upload incomplete", "received": u.received, "size_bytes": u.size_bytes})
    data = b"".join(store().get(upload_chunk_key(u.firm_id, u.id, n)) for n in range(u.chunks))
    try:
        with c.db.begin_nested():
            d = ingest(c, u.engagement_id, u.filename, data, u.source, u.entity_id)
        u.status, u.document_id = "complete", d.id
        result = {"filename": u.filename, "ok": True, "document": doc_out(d)}
    except ScanError as e:
        u.status = "aborted"
        result = {"filename": u.filename, "ok": False, "error": str(e)}
    _drop_chunks(u)
    return result


@router.delete("/uploads/{upload_id}")
def abort_upload(upload_id: uuid.UUID, c: Ctx = Depends(ctx)):
    u = _session(c, upload_id, lock=True)
    if u.status == "open":
        _drop_chunks(u)
        u.status = "aborted"
    return session_out(u)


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


PAGED_MIME = ("application/pdf", "image/")


@router.get("/documents/{document_id}/source-preview")
def source_preview(document_id: uuid.UUID, ref: str | None = None, c: Ctx = Depends(ctx)):
    """Rows / lines around an evidence location for CSV, XLSX, JSON and text files (no page image)."""
    d = get_document(c, document_id)
    if d.status == "rejected":
        raise HTTPException(410, "rejected documents are not retained")
    if (d.mime or "").startswith(PAGED_MIME):
        raise HTTPException(409, "this document has page images; open the page instead")
    try:
        out = preview.build(d.mime, d.original_filename, store().get(d.storage_key), ref)
    except (ValueError, UnicodeDecodeError) as e:
        raise HTTPException(422, f"cannot preview this file: {e}")
    return {"document_id": str(d.id), "document_name": d.generated_name or d.original_filename, "ref": ref, **out}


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
