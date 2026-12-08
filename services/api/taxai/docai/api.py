"""DOCAI-B API: review queue, fields, field review (F-012), evidence (F-011), document summary,
anomaly hints (F-017) and eval harness results (F-057)."""
import uuid
from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import case, func, select

from taxai import audit
from taxai.deps import Ctx, ctx
from taxai.docai.anomalies import DISCLAIMER
from taxai.docai.fields import parse_date, parse_id, parse_money, spec
from taxai.docai.models import DocAnomaly, DocInsight
from taxai.documents.api import PAGED_MIME, get_document
from taxai.documents.preview import parse_ref
from taxai.models import Document, ExtractedField, Page, Transaction, utcnow
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["docai"])


def field_out(f: ExtractedField, ins: DocInsight | None = None) -> dict:
    note = None
    if ins is not None:
        reasons = (ins.routing or {}).get("reasons", {}).get(str(f.id))
        note = "; ".join(reasons) if reasons else (ins.extraction or {}).get("notes", {}).get(f.field_key)
    return {"id": str(f.id), "document_id": str(f.document_id), "field_key": f.field_key, "data_type": f.data_type,
            "value_text": f.value_text, "value_paise": f.value_paise,
            "value_date": f.value_date.isoformat() if f.value_date else None, "confidence": f.confidence,
            "critical": f.critical, "page_no": f.page_no, "bbox": f.bbox, "snippet": f.snippet,
            "extractor": f.extractor, "parser_version": f.parser_version, "status": f.status,
            "review_reason": note, "reviewed_by": str(f.reviewed_by) if f.reviewed_by else None,
            "reviewed_at": f.reviewed_at.isoformat() if f.reviewed_at else None}


def _insights(db, doc_ids) -> dict:
    if not doc_ids:
        return {}
    return {i.document_id: i for i in db.scalars(select(DocInsight).where(DocInsight.document_id.in_(list(doc_ids))))}


@router.get("/engagements/{engagement_id}/review-queue")
def review_queue(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    get_engagement(c, engagement_id)
    rows = list(c.db.execute(
        select(ExtractedField, Document).join(Document, Document.id == ExtractedField.document_id)
        .where(Document.engagement_id == engagement_id, ExtractedField.status == "needs_review",
               Document.status.notin_(["rejected"]))
        .order_by(case((ExtractedField.critical, 0), else_=1), ExtractedField.confidence, Document.created_at,
                  ExtractedField.field_key)))
    ins = _insights(c.db, {d.id for _, d in rows})
    return [field_out(f, ins.get(d.id)) | {"document": {"id": str(d.id), "original_filename": d.original_filename,
                                                       "generated_name": d.generated_name, "doc_type": d.doc_type}}
            for f, d in rows]


@router.get("/documents/{document_id}/fields")
def list_fields(document_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    d = get_document(c, document_id)
    ins = _insights(c.db, [d.id]).get(d.id)
    fs = c.db.scalars(select(ExtractedField).where(ExtractedField.document_id == d.id)
                      .order_by(case((ExtractedField.critical, 0), else_=1), ExtractedField.field_key))
    return [field_out(f, ins) for f in fs]


class FieldReview(BaseModel):
    action: str  # confirm | correct | reject
    value_text: str | None = None
    value_paise: int | None = None
    value_date: date | None = None
    reason: str | None = None


def _snapshot(f: ExtractedField) -> dict:
    return {"status": f.status, "value_text": f.value_text, "value_paise": f.value_paise,
            "value_date": f.value_date.isoformat() if f.value_date else None, "confidence": f.confidence,
            "page_no": f.page_no, "bbox": f.bbox, "snippet": f.snippet, "extractor": f.extractor,
            "parser_version": f.parser_version}


@router.patch("/fields/{field_id}")
def review_field(field_id: uuid.UUID, body: FieldReview, c: Ctx = Depends(ctx)):
    f = c.db.get(ExtractedField, field_id)
    if not f:
        raise HTTPException(404, "field not found")
    d = get_document(c, f.document_id)
    # Critical values need a reviewer (human confirmation, AI-02); other fields any preparer.
    c.require("review" if f.critical else "write")
    before = _snapshot(f)
    reason = (body.reason or "").strip()
    if body.action == "confirm":
        if f.value_text is None and f.value_paise is None and f.value_date is None:
            raise HTTPException(409, "nothing to confirm: the value is empty; use correct with the value from the source")
        f.status = "confirmed"
    elif body.action == "correct":
        if not reason:
            raise HTTPException(422, "reason is required to correct a value")
        if f.data_type == "money":
            paise = body.value_paise if body.value_paise is not None else parse_money(body.value_text)
            if paise is None:
                raise HTTPException(422, "money needs value_paise (integer) or value_text like 1,23,456.78")
            f.value_paise, f.value_text = paise, body.value_text or None
        elif f.data_type == "date":
            dv = body.value_date or parse_date(body.value_text)
            if dv is None:
                raise HTTPException(422, "date needs value_date (YYYY-MM-DD) or value_text like 31/03/2026")
            f.value_date, f.value_text = dv, body.value_text or None
        else:
            if not (body.value_text or "").strip():
                raise HTTPException(422, "value_text is required")
            sp = spec(d.doc_type, f.field_key)
            v = body.value_text.strip()
            if f.data_type == "id" and sp and sp.pattern and parse_id(v, sp.pattern) is None:
                raise HTTPException(422, f"value does not look like a valid {f.field_key}")
            f.value_text = v
        f.status = "corrected"
        f.confidence = 1.0
        # page_no / bbox / snippet are deliberately untouched: the evidence link of a revised field
        # stays the source region the reviewer looked at (AI-03, immutable evidence linkage).
    elif body.action == "reject":
        if not reason:
            raise HTTPException(422, "reason is required to reject a value")
        f.status = "rejected"
    else:
        raise HTTPException(422, "action must be confirm, correct or reject")
    f.reviewed_by, f.reviewed_at = c.user_id, utcnow()
    action = {"confirm": "field.confirmed", "correct": "field.corrected", "reject": "field.rejected"}[body.action]
    audit.record(c.db, c.firm_id, c.user_id, action, "field", f.id, before=before, after=_snapshot(f), reason=reason or None, document_id=str(d.id),
                 field_key=f.field_key)
    c.db.flush()
    _maybe_ready(c, d)
    return field_out(f, _insights(c.db, [d.id]).get(d.id))


def _maybe_ready(c: Ctx, d: Document) -> None:
    """A document held only for field review becomes ready once nothing is left to review."""
    if d.status != "needs_review" or d.duplicate_of is not None or d.doc_type in (None, "unknown"):
        return
    # Review-class parser warnings (totals mismatch, unparsed rows, period problems: `parse:<code>: ...`
    # flags from stage 60) are not fields; confirming the fields does not answer them, so such a document
    # stays in review (its transactions must not count as verified, e.g. for tax-software exports).
    try:
        from taxai.parsers.stages import FLAG_PREFIX, REVIEW_CODES
    except Exception:  # parsers not installed
        FLAG_PREFIX, REVIEW_CODES = "parse:", set()
    if any(str(fl).startswith(FLAG_PREFIX) and str(fl)[len(FLAG_PREFIX):].split(":", 1)[0] in REVIEW_CODES
           for fl in d.quality_flags or []):
        return
    left = c.db.scalar(select(func.count()).select_from(ExtractedField).where(
        ExtractedField.document_id == d.id, ExtractedField.status == "needs_review"))
    if left == 0:
        d.status = "ready"
        audit.record(c.db, c.firm_id, c.user_id, "document.reviewed", "document", d.id,
                     before={"status": "needs_review"}, after={"status": "ready"})


class AcceptWarnings(BaseModel):
    reason: str


ACCEPTED_PREFIX = "accepted:"


@router.post("/documents/{document_id}/accept-warnings")
def accept_warnings(document_id: uuid.UUID, body: AcceptWarnings, c: Ctx = Depends(ctx)):
    """A reviewer accepts a document's review-class parser warnings (e.g. a totals difference they
    verified against the issuer's copy). Fields still needing review must be answered first; the
    warnings stay visible, marked accepted, and the decision is audited with its reason."""
    c.require("review")
    d = get_document(c, document_id)
    reason = (body.reason or "").strip()
    if len(reason) < 5:
        raise HTTPException(422, "a reason of at least 5 characters is required")
    if d.status != "needs_review":
        raise HTTPException(409, f"document is {d.status}, not awaiting review")
    pending = c.db.scalar(select(func.count()).select_from(ExtractedField).where(
        ExtractedField.document_id == d.id, ExtractedField.status == "needs_review"))
    if pending:
        raise HTTPException(409, f"{pending} field(s) still need review; confirm, correct or reject them first")
    try:
        from taxai.parsers.stages import FLAG_PREFIX
    except Exception:
        FLAG_PREFIX = "parse:"
    flags = list(d.quality_flags or [])
    accepted = [f for f in flags if str(f).startswith(FLAG_PREFIX)]
    if not accepted:
        raise HTTPException(409, "document has no parser warnings to accept")
    d.quality_flags = [ACCEPTED_PREFIX + f if str(f).startswith(FLAG_PREFIX) else f for f in flags]
    d.status = "ready"
    audit.record(c.db, c.firm_id, c.user_id, "document.warnings_accepted", "document", d.id,
                 before={"status": "needs_review", "warnings": accepted}, after={"status": "ready"}, reason=reason)
    from taxai.documents.api import doc_out
    return doc_out(d)


@router.get("/evidence/{ref_type}/{ref_id}")
def evidence(ref_type: str, ref_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    if ref_type == "field":
        f = c.db.get(ExtractedField, ref_id)
        if not f:
            raise HTTPException(404, "field not found")
        doc_id, page_no, bbox, snippet = f.document_id, f.page_no, f.bbox, f.snippet
        extra = {"field_key": f.field_key, "value_text": f.value_text, "value_paise": f.value_paise,
                 "value_date": f.value_date.isoformat() if f.value_date else None, "parser_version": f.parser_version}
    elif ref_type == "transaction":
        t = c.db.get(Transaction, ref_id)
        if not t:
            raise HTTPException(404, "transaction not found")
        doc_id, page_no, bbox = t.document_id, t.page_no, t.bbox
        snippet = (t.extra or {}).get("snippet") or t.description
        extra = {"amount_paise": t.amount_paise, "direction": t.direction,
                 "txn_date": t.txn_date.isoformat() if t.txn_date else None, "parser_version": t.parser_version}
    else:
        raise HTTPException(422, "ref_type must be field or transaction")
    d = get_document(c, doc_id)  # enforces engagement / client scoping
    page = c.db.scalar(select(Page).where(Page.document_id == d.id, Page.page_no == page_no)) if page_no else None
    preview_url = None  # CSV / XLSX / JSON / text: rows around the referenced location instead of a page image
    if not page_no and not (d.mime or "").startswith(PAGED_MIME):
        ref = parse_ref(snippet)
        preview_url = f"/v1/documents/{d.id}/source-preview" + (f"?ref={quote(ref)}" if ref else "")
    return {"document_id": str(d.id), "document_name": d.generated_name or d.original_filename,
            "original_filename": d.original_filename, "page_no": page_no, "bbox": bbox, "snippet": snippet,
            "page_width": page.width if page else None, "page_height": page.height if page else None,
            "image_url": f"/v1/documents/{d.id}/pages/{page_no}/image" if page_no else None,
            "file_url": f"/v1/documents/{d.id}/file", "available": bool(page_no and bbox),
            "preview_url": preview_url,
            "ref_type": ref_type, "ref_id": str(ref_id), **extra}


@router.get("/engagements/{engagement_id}/document-summary")
def document_summary(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    get_engagement(c, engagement_id)
    docs = list(c.db.scalars(select(Document).where(Document.engagement_id == engagement_id).order_by(Document.created_at)))
    ins = _insights(c.db, [d.id for d in docs])
    by_type, by_status, by_lang = {}, {}, {}
    for d in docs:
        by_type[d.doc_type or "unknown"] = by_type.get(d.doc_type or "unknown", 0) + 1
        by_status[d.status] = by_status.get(d.status, 0) + 1
        by_lang[d.language or "und"] = by_lang.get(d.language or "und", 0) + 1
    name = lambda d: d.generated_name or d.original_filename  # noqa: E731
    pending = c.db.scalar(select(func.count()).select_from(ExtractedField).join(
        Document, Document.id == ExtractedField.document_id).where(
        Document.engagement_id == engagement_id, ExtractedField.status == "needs_review"))
    critical_pending = c.db.scalar(select(func.count()).select_from(ExtractedField).join(
        Document, Document.id == ExtractedField.document_id).where(
        Document.engagement_id == engagement_id, ExtractedField.status == "needs_review", ExtractedField.critical))
    anomaly_count = c.db.scalar(select(func.count()).select_from(DocAnomaly).where(DocAnomaly.engagement_id == engagement_id))
    order = {t: i for i, t in enumerate(["bank_statement", "ledger", "form16", "salary_slip", "form26as", "ais", "tis",
                                         "gstr2b", "purchase_register", "sales_register", "invoice", "capital_gains",
                                         "rent_receipt", "investment_proof", "other", "unknown"])}
    return {
        "total": len(docs), "by_type": by_type, "by_status": by_status, "by_language": by_lang,
        "fields_needing_review": pending, "critical_fields_needing_review": critical_pending,
        "anomaly_hints": anomaly_count,
        "quality_flags": [{"document_id": str(d.id), "name": name(d), "flags": d.quality_flags}
                          for d in docs if d.quality_flags],
        "duplicates": [{"document_id": str(d.id), "name": name(d), "duplicate_of": str(d.duplicate_of),
                        "status": d.status,
                        "relation": next((s["relation"] for s in (ins[d.id].similar if d.id in ins else [])
                                          if s["document_id"] == str(d.duplicate_of)), "exact")}
                       for d in docs if d.duplicate_of],
        "versions": [{"document_id": str(d.id), "name": name(d), "version_of": str(d.version_of)}
                     for d in docs if d.version_of],
        # F-014 index: standardised names in folder order (type, then period/name)
        "index": [{"document_id": str(d.id), "generated_name": d.generated_name, "original_filename": d.original_filename,
                   "doc_type": d.doc_type, "status": d.status}
                  for d in sorted(docs, key=lambda d: (order.get(d.doc_type or "unknown", 99), name(d)))
                  if d.status != "rejected"],
    }


@router.get("/documents/{document_id}/anomalies")
def document_anomalies(document_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    d = get_document(c, document_id)
    rows = c.db.scalars(select(DocAnomaly).where(DocAnomaly.document_id == d.id).order_by(DocAnomaly.code))
    return {"document_id": str(d.id), "informational": True, "disclaimer": DISCLAIMER,
            "hints": [{"id": str(a.id), "code": a.code, "severity": a.severity, "message": a.message,
                       "page_no": a.page_no, "bbox": a.bbox, "field_keys": a.field_keys, "details": a.details,
                       "engine_version": a.engine_version} for a in rows]}


@router.get("/documents/{document_id}/insight")
def document_insight(document_id: uuid.UUID, c: Ctx = Depends(ctx)):
    """Detail behind the document's summary columns: quality metrics, page classes, language, similarity."""
    c.require("read")
    d = get_document(c, document_id)
    i = _insights(c.db, [d.id]).get(d.id)
    if not i:
        raise HTTPException(404, "not analysed yet")
    return {"document_id": str(d.id), "language": i.language, "ocr": i.ocr, "quality": i.quality,
            "classification": {k: v for k, v in (i.classification or {}).items()}, "page_classes": i.page_classes,
            "period": i.period, "similar": i.similar, "pdf": i.pdf, "extraction": i.extraction, "routing": i.routing,
            "engine_version": i.engine_version}


# ---------------------------------------------------------------- evals (F-057)

@router.get("/evals/latest")
def evals_latest(pack: str | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    from taxai.evals.harness import run_out
    from taxai.evals.models import EvalRun
    q = select(EvalRun).order_by(EvalRun.created_at.desc()).limit(1)
    if pack:
        q = q.where(EvalRun.pack == pack)
    r = c.db.scalar(q)
    if not r:
        raise HTTPException(404, "no eval runs yet")
    return run_out(r)


class EvalRequest(BaseModel):
    pack: str = "builtin"
    thresholds: dict | None = None


@router.post("/evals/run")
def evals_run(body: EvalRequest, c: Ctx = Depends(ctx)):
    c.require("admin")
    from taxai.evals.gold import load
    from taxai.evals.harness import run_out, run_pack
    from taxai.evals.models import EvalRun
    if "/" in body.pack or "\\" in body.pack or ".." in body.pack:
        raise HTTPException(422, "pack must be a named pack, not a path")
    try:
        docs = load(body.pack)
    except KeyError as e:
        raise HTTPException(404, str(e))
    out = run_pack(body.pack, body.thresholds, db=c.db, store=True, triggered_by=f"api:{c.user_id}", docs=docs)
    audit.record(c.db, c.firm_id, c.user_id, "eval.run", "eval_run", out["id"],
                 after={"pack": body.pack, "passed": out["passed"]})
    return run_out(c.db.get(EvalRun, uuid.UUID(out["id"])))
