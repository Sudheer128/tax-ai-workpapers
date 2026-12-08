"""DOCAI-B pipeline stages: 20 text/OCR, 30 quality, 40 classify, 50 near-dup/version,
62 LLM fallback extraction, 75 confidence routing + anomaly hints, 80 rename.

All stages are idempotent (delete-then-insert of their own derived rows) and never undo a human
decision: a human-set doc_type, a reviewed field, a resolved duplicate or an edited name survive
reprocessing.

Near-duplicates / versions and transactions (F-013):
- Stage 50 links a near-duplicate or revised version to the earlier document through
  `documents.duplicate_of` (so the core POST /documents/{id}/resolve-duplicate works for it) and
  sends the document to review. It never sets `version_of` itself.
- Stage 75 holds the transactions of a document with an unresolved `duplicate_of`
  (`transactions.superseded = true`), so nothing is double-posted before a person decides.
- A person then chooses: keep_both (duplicate_of cleared, reprocessed, transactions released),
  discard (rejected), or supersede (core sets version_of = old document). For a superseding document
  stage 60 (parsers) is expected to mark the older document's transactions superseded; stage 75
  enforces the same rule defensively, so a superseded statement can never be posted alongside its
  revision.
"""
import logging
import uuid

from sqlalchemy import delete, select, update

from taxai.docai import ENGINE_VERSION, anomalies, classify, engine, naming, offline  # noqa: F401 (offline handlers)
from taxai.docai import quality as qualitymod
from taxai.docai import similarity
from taxai.docai import text as textmod
from taxai.docai.extract import EXTRACTOR, citation_valid, llm_extract
from taxai.docai.fields import is_critical, is_other
from taxai.docai.models import DocAnomaly, DocInsight
from taxai.models import AuditEvent, Client, Document, Engagement, ExtractedField, Firm, Page, Transaction
from taxai.pipeline import stage
from taxai.sandbox import SandboxError

log = logging.getLogger("taxai.docai")

REVIEWED = ("confirmed", "corrected", "rejected")
DEFAULT_CRITICAL_THRESHOLD = 0.9
NONCRITICAL_THRESHOLD = 0.6


def insight_for(db, doc: Document) -> DocInsight:
    ins = db.scalar(select(DocInsight).where(DocInsight.document_id == doc.id))
    if ins is None:
        ins = DocInsight(firm_id=doc.firm_id, document_id=doc.id)
        db.add(ins)
        db.flush()
    return ins


def _settings(db, doc) -> dict:
    f = db.get(Firm, doc.firm_id)
    return dict(f.settings or {}) if f else {}


def _flag(doc: Document, ins: DocInsight, reason: str) -> None:
    flags = list(doc.quality_flags or [])
    if reason not in flags:
        flags.append(reason)
    doc.quality_flags = flags
    ins.own_flags = list(ins.own_flags or []) + [reason]


def _audit_exists(db, doc_id, action: str, key: str | None = None) -> bool:
    rows = db.scalars(select(AuditEvent).where(AuditEvent.entity_type == "document",
                                               AuditEvent.entity_id == str(doc_id), AuditEvent.action == action))
    return any(key is None or key in (r.after or {}) for r in rows)


# ---------------------------------------------------------------- 20 text / OCR (+ F-016 language)

@stage(20, "text_ocr")
def text_ocr(db, doc, state):
    ins = insight_for(db, doc)
    # reset only the flags this module added last time (scanner warnings from stage 10 stay)
    doc.quality_flags = [f for f in (doc.quality_flags or []) if f not in set(ins.own_flags or [])]
    ins.own_flags, ins.engine_version = [], ENGINE_VERSION
    state["docai_issues"] = []
    try:
        analysis = engine.read(doc.original_filename, doc.mime, state["data"])
    except SandboxError as e:
        analysis = {"kind": "error", "pages": [], "text": "", "metadata": {}, "page_count": None}
        state["docai_issues"].append({"code": "unreadable", "page_no": None, "needs_review": True, "metric": {},
                                      "reason": f"The file could not be read ({str(e)[:160]}). Please upload a clean copy."})
    allow_vision = bool(_settings(db, doc).get("docai_vision_ocr", True))
    ocr_info = engine.ocr(doc.firm_id, analysis, db=db, allow_vision=allow_vision)
    for u in ocr_info["unavailable"]:
        state["docai_issues"].append({
            "code": "ocr_unavailable", "page_no": u["page_no"], "needs_review": True, "metric": {},
            "reason": f"OCR unavailable: page {u['page_no']} has no text layer and no OCR engine could read it "
                      f"({u['reason'][:120]}). Values on this page need manual entry."})
    db.execute(delete(Page).where(Page.document_id == doc.id))
    pages = []
    for p in analysis.get("pages") or []:
        p.pop("png_b64", None)  # renders are only needed for OCR
        row = {"page_no": p["page_no"], "width": p["width"], "height": p["height"], "text": p.get("text") or "",
               "words": p.get("words") or [], "ocr": bool(p.get("ocr"))}
        db.add(Page(firm_id=doc.firm_id, document_id=doc.id, **row))
        pages.append(row)
    db.flush()
    doc.page_count = analysis.get("page_count")
    state["analysis"], state["pages"] = analysis, pages
    state["text"] = engine.full_text(analysis)
    lang, details = textmod.detect_language(state["text"])
    doc.language = lang
    ins.language = details | {"language": lang, "name": textmod.LANG_NAMES.get(lang, lang)}
    ins.ocr = ocr_info
    ins.pdf = {k: analysis.get(k) for k in ("kind", "metadata", "eof_count", "is_incremental", "xref_count")}


# ---------------------------------------------------------------- 30 quality (AI-09)

@stage(30, "quality")
def quality(db, doc, state):
    ins = insight_for(db, doc)
    issues = qualitymod.assess(state.get("analysis") or {}) + state.get("docai_issues", [])
    ins.quality = issues
    for it in issues:
        _flag(doc, ins, it["reason"])
        if it["needs_review"]:
            state["needs_review"] = True


# ---------------------------------------------------------------- 40 classify (F-009, AI-01)

@stage(40, "classify")
def classify_stage(db, doc, state):
    ins = insight_for(db, doc)
    pages = state.get("pages") or []
    ins.page_classes = classify.page_classes(pages)
    if doc.doc_type and doc.doc_type not in ("unknown",) and doc.doc_type_confidence == 1.0:
        ins.classification = {"method": "human", "doc_type": doc.doc_type}
        return  # a person set the type; never overridden
    res = classify.classify(state.get("text") or "", doc.original_filename, doc.mime, state.get("data") or b"",
                            pages, firm_id=doc.firm_id, db=db)
    doc.doc_type, doc.doc_type_confidence = res["doc_type"], res["confidence"]
    ins.classification = res
    if res["doc_type"] == "unknown":
        best = res.get("best_candidate")
        hint = f" (closest match: {best.replace('_', ' ')}, {res['best_confidence']:.0%})" if best else ""
        _flag(doc, ins, f"Document type could not be determined confidently{hint}; please set the type.")
        state["needs_review"] = True
    confident = {c["doc_type"] for c in ins.page_classes if c["doc_type"] != "unknown"}
    if len(confident) > 1:
        _flag(doc, ins, "Pages look like different document types (" + ", ".join(sorted(confident)).replace("_", " ")
              + "); consider splitting the file.")


# ---------------------------------------------------------------- 50 near-duplicate / version (F-013)

@stage(50, "near_duplicates")
def near_duplicates(db, doc, state):
    ins = insight_for(db, doc)
    text = state.get("text") or ""
    ins.period = textmod.detect_period(text)
    ins.minhash = similarity.minhash(text)
    ins.identifiers = similarity.identifiers(text)
    resolved = _audit_exists(db, doc.id, "document.duplicate_resolved") or doc.version_of is not None
    if not resolved:
        doc.duplicate_of = None  # recomputed below; exact duplicates never reach the pipeline
    elif doc.version_of is not None and doc.duplicate_of is not None:
        # A person linked this document as a revision (version_of). A leftover near-duplicate link to
        # the same document, or to an older document that already has a newer version (it is
        # superseded, e.g. the original of the version chain), is answered by that decision; holding
        # the rows would leave no live statement at all. A link to any other live document stays.
        dup = doc.duplicate_of
        if dup == doc.version_of or db.scalar(select(Document.id).where(
                Document.version_of == dup, Document.status.notin_(["rejected"])).limit(1)) is not None:
            doc.duplicate_of = None
    similar = []
    if ins.minhash and doc.doc_type not in (None, "unknown"):
        rows = db.execute(
            select(Document, DocInsight).join(DocInsight, DocInsight.document_id == Document.id)
            .where(Document.engagement_id == doc.engagement_id, Document.id != doc.id,
                   Document.doc_type == doc.doc_type, Document.status.notin_(["rejected", "duplicate"]),
                   Document.created_at <= doc.created_at)
            .order_by(Document.created_at))
        for other, oins in rows:
            if not similarity.same_party(ins.identifiers, oins.identifiers or []):
                continue  # e.g. two different bank accounts for the same month
            sim = similarity.jaccard_estimate(ins.minhash, oins.minhash or [])
            same_period = (ins.period or {}).get("key") == (oins.period or {}).get("key")
            if sim >= similarity.NEAR_DUP and (same_period or not ins.period or not oins.period):
                rel = "near_duplicate"
            elif ins.period and same_period and sim >= similarity.VERSION_MIN:
                rel = "version_candidate"
            else:
                continue
            similar.append({"document_id": str(other.id), "relation": rel, "similarity": round(sim, 3),
                            "period": (ins.period or {}).get("key"), "name": other.original_filename})
    ins.similar = similar
    if similar and not resolved:
        top = sorted(similar, key=lambda s: (s["relation"] != "near_duplicate", -s["similarity"]))[0]
        doc.duplicate_of = uuid.UUID(top["document_id"])
        if top["relation"] == "near_duplicate":
            msg = (f"Near-duplicate of “{top['name']}” ({top['similarity']:.0%} similar). Kept but not posted until "
                   "you resolve it: keep both, discard, or supersede.")
        else:
            msg = (f"Possible revised version of “{top['name']}” (same period {top['period']}). Kept but not posted "
                   "until you choose supersede (use this version) or keep both.")
        _flag(doc, ins, msg)
        state["needs_review"] = True


# ---------------------------------------------------------------- 62 LLM fallback extraction (F-010, AI-02)

@stage(62, "llm_fallback_extract")
def llm_fallback(db, doc, state):
    ins = insight_for(db, doc)
    pages = state.get("pages") or []
    existing = list(db.scalars(select(ExtractedField).where(ExtractedField.document_id == doc.id)))
    reviewed_mine = [f for f in existing if f.extractor == EXTRACTOR and f.status in REVIEWED]
    for f in existing:
        if f.extractor == EXTRACTOR and f.status not in REVIEWED:
            db.delete(f)
    db.flush()
    present = [{"field_key": f.field_key, "value_text": f.value_text, "value_paise": f.value_paise,
                "value_date": f.value_date} for f in existing if f.extractor != EXTRACTOR or f.status in REVIEWED]
    # a reviewed (even rejected) fallback field is a human decision: never re-asked
    asked_already = {f.field_key for f in reviewed_mine}
    missing = [k for k in engine.fallback_keys(doc.doc_type, present) if k not in asked_already]
    notes = {}
    if missing and not pages:
        notes = {k: "no page text with word positions (spreadsheet/text file); value must come from the parser"
                 for k in missing}
        missing = []
    out = llm_extract(doc.firm_id, doc.doc_type, pages, missing, db=db) if missing else []
    for f in out:
        if f.get("note"):
            notes[f["field_key"]] = f["note"]
        db.add(ExtractedField(
            firm_id=doc.firm_id, document_id=doc.id, field_key=f["field_key"], data_type=f["data_type"],
            value_text=f["value_text"], value_paise=f["value_paise"], value_date=f["value_date"],
            confidence=f["confidence"], critical=f["critical"], page_no=f["page_no"], bbox=f["bbox"],
            snippet=f["snippet"], extractor=EXTRACTOR, parser_version=ENGINE_VERSION,
            status="needs_review" if f["value_text"] is None and f["value_paise"] is None and f["value_date"] is None
            else "auto"))
    db.flush()
    ins.extraction = {"asked": missing, "notes": notes}


# ---------------------------------------------------------------- 75 confidence routing + anomaly hints

def _citation_ok(f: ExtractedField, pages_by_no: dict) -> bool | None:
    """Does the evidence box actually contain the value? None when there is nothing to check."""
    if f.page_no is None or not f.bbox or f.page_no not in pages_by_no:
        return None
    return citation_valid(f.data_type, f.value_text, f.value_paise, f.value_date, pages_by_no[f.page_no], f.bbox)


def _fieldmap(fields) -> dict[str, dict]:
    rank = {"corrected": 0, "confirmed": 1, "auto": 2, "needs_review": 3, "rejected": 9}
    out: dict[str, dict] = {}
    for f in sorted(fields, key=lambda f: rank.get(f.status, 5)):
        if f.status == "rejected" or f.field_key in out:
            continue
        out[f.field_key] = {"value_paise": f.value_paise, "page_no": f.page_no, "bbox": f.bbox}
    return out


def _txn_dicts(db, doc_id) -> list[dict]:
    rows = db.scalars(select(Transaction).where(Transaction.document_id == doc_id).order_by(Transaction.row_index))
    return [{"row_index": t.row_index, "txn_date": t.txn_date, "amount_paise": t.amount_paise, "direction": t.direction,
             "balance_paise": t.balance_paise, "page_no": t.page_no, "bbox": t.bbox} for t in rows]


def _history(db, doc) -> dict[str, list[tuple[str, int]]]:
    eng = db.get(Engagement, doc.engagement_id)
    eng_ids = [doc.engagement_id] + ([eng.prior_engagement_id] if eng and eng.prior_engagement_id else [])
    rows = db.execute(
        select(ExtractedField, Document).join(Document, Document.id == ExtractedField.document_id)
        .where(Document.engagement_id.in_(eng_ids), Document.id != doc.id, Document.doc_type == doc.doc_type,
               Document.status.notin_(["rejected", "duplicate"]), Document.duplicate_of.is_(None),
               ExtractedField.value_paise.is_not(None), ExtractedField.status != "rejected"))
    hist: dict[str, list[tuple[str, int]]] = {}
    seen = set()
    for f, d in rows:
        if (d.id, f.field_key) in seen:
            continue
        seen.add((d.id, f.field_key))
        hist.setdefault(f.field_key, []).append((d.generated_name or d.original_filename, f.value_paise))
    return hist


@stage(75, "confidence_routing")
def confidence_routing(db, doc, state):
    ins = insight_for(db, doc)
    settings = _settings(db, doc)
    threshold = float(settings.get("docai_critical_threshold", DEFAULT_CRITICAL_THRESHOLD))
    fields = list(db.scalars(select(ExtractedField).where(ExtractedField.document_id == doc.id)))
    txns = _txn_dicts(db, doc.id)
    analysis = state.get("analysis") or {}

    # --- anomaly hints (F-017 / AI-10), informational only
    hints = []
    hints += anomalies.running_balance(txns)
    hints += anomalies.date_order(txns, ins.period if doc.doc_type == "bank_statement" else None)
    hints += anomalies.arithmetic(doc.doc_type or "", _fieldmap(fields), txns)
    hints += anomalies.pdf_structure(analysis, ins.period)
    hints += anomalies.font_consistency(analysis)
    hints += anomalies.period_outliers(doc.doc_type or "", _fieldmap(fields), _history(db, doc))
    hints += anomalies.transaction_outliers(txns)
    db.execute(delete(DocAnomaly).where(DocAnomaly.document_id == doc.id))
    for h in hints:
        db.add(DocAnomaly(firm_id=doc.firm_id, document_id=doc.id, engagement_id=doc.engagement_id, code=h["code"],
                          severity="info", message=h["message"], page_no=h["page_no"], bbox=h["bbox"],
                          field_keys=h["field_keys"], details=h["details"], engine_version=ENGINE_VERSION))
    flagged_keys = {k for h in hints for k in h["field_keys"]}

    # --- routing (F-012): no low-confidence or unverifiable critical value stays automatic
    pages_by_no = {p["page_no"]: p for p in state.get("pages") or []}
    reasons: dict[str, list[str]] = {}
    for f in fields:
        if f.status in REVIEWED or is_other(f.field_key):
            continue  # generic `other.*` captures are informational: never routed to review
        why = []
        has_value = any(v is not None for v in (f.value_text, f.value_paise, f.value_date))
        critical = f.critical or is_critical(doc.doc_type, f.field_key)
        if critical and not f.critical:
            f.critical = True
        if critical:
            if not has_value:
                why.append("critical value missing")
            if f.confidence < threshold:
                why.append(f"confidence {f.confidence:.2f} below {threshold:.2f}")
            if f.page_no in pages_by_no and pages_by_no[f.page_no].get("ocr"):
                why.append("read by OCR")
            if f.field_key in flagged_keys:
                why.append("involved in a consistency hint")
            # a derived value (e.g. FY from the printed AY) cites the value it was derived from, so
            # its box holds that source value, not the result; computed totals have no box at all
            derived = f.extractor in ("derived", "computed")
            if has_value and not derived and _citation_ok(f, pages_by_no) is False:
                why.append("evidence region does not contain the value")
            # Spreadsheets/CSV/JSON have row/cell provenance (snippet) instead of a page box.
            structured = not (doc.mime == "application/pdf" or doc.mime.startswith("image/"))
            if has_value and f.page_no is None and not (structured and f.snippet):
                why.append("no source location")
        elif f.confidence < NONCRITICAL_THRESHOLD or not has_value:
            why.append(f"confidence {f.confidence:.2f} below {NONCRITICAL_THRESHOLD:.2f}")
        if why:
            f.status = "needs_review"
            reasons[str(f.id)] = why
        elif f.status == "needs_review":
            f.status = "auto"
    if any(f.status == "needs_review" and f.critical for f in fields):
        state["needs_review"] = True

    # --- hold transactions of unresolved duplicates/versions; supersede replaced versions
    held = doc.duplicate_of is not None
    replaced_by_newer = db.scalar(select(Document.id).where(Document.version_of == doc.id,
                                                            Document.status.notin_(["rejected"])).limit(1)) is not None
    db.execute(update(Transaction).where(Transaction.document_id == doc.id)
               .values(superseded=held or replaced_by_newer))
    if doc.version_of is not None:
        db.execute(update(Transaction).where(Transaction.document_id == doc.version_of).values(superseded=True))
    ins.routing = {"threshold": threshold, "reasons": reasons, "held_transactions": held,
                   "superseded_document": str(doc.version_of) if doc.version_of else None}


# ---------------------------------------------------------------- 80 rename (F-014)

@stage(80, "rename")
def rename(db, doc, state):
    if _audit_exists(db, doc.id, "document.updated", "generated_name"):
        return  # a person named it
    ins = insight_for(db, doc)
    eng = db.get(Engagement, doc.engagement_id)
    client = db.get(Client, eng.client_id) if eng else None
    pfx = naming.prefix(eng.financial_year if eng else "", client.name if client else "client", doc.doc_type,
                        (ins.period or {}).get("key"))
    if naming.seq_of(doc.generated_name, pfx):
        return
    used = [naming.seq_of(n, pfx) for n in db.scalars(
        select(Document.generated_name).where(Document.engagement_id == doc.engagement_id, Document.id != doc.id,
                                              Document.generated_name.like(pfx.replace("_", "\\_") + "\\_%")))]
    doc.generated_name = naming.build(pfx, max([u for u in used if u] or [0]) + 1, doc.original_filename)
