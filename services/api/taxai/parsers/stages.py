"""Pipeline stages owned by DOCAI-A.

60 "parse": detect type if unknown -> run the deterministic parser -> write ExtractedField + Transaction rows
            (delete-then-insert, so re-runs never duplicate) -> period checks (wrong-year Form 26AS / 168 is
            blocked, F-021 / T-008) -> supersede older versions (F-013).
            Documents whose rows were produced by an integration import (`parser_version` starting
            `integ-`: Tally, Zoho, mapped Excel/CSV) are left alone: those rows are authoritative and
            are never deleted or duplicated by a re-parse.
            Page usage is metered once by billing on the `document_processed` hook (PLATFORM owns
            credits); this stage does not meter, so a page is never charged twice.
65 "normalize": canonical counterparty / reference / tax-id clean-ups on this document's rows.
"""
import logging
import uuid

from sqlalchemy import delete, or_, select, update

from taxai.models import Document, Engagement, ExtractedField, Page, Transaction
from taxai.parsers import registry
from taxai.parsers.base import REVIEW_THRESHOLD, ParseResult
from taxai.parsers.money import fy_bounds, fy_of
from taxai.parsers.normalize import normalize_txn_values, tax_id
from taxai.pipeline import Reject, stage

log = logging.getLogger("taxai.parsers.stages")

# Warning codes that send the document to human review; others are informational hints.
REVIEW_CODES = {"totals_mismatch", "summary_mismatch", "running_balance_break", "closing_balance_mismatch",
                "carried_forward_mismatch", "row_unparsed", "missing_fields", "period_mismatch", "period_inconsistent",
                "period_unverified", "invoice_value_mismatch", "parse_error", "no_table", "date_outside_period"}
REVIEWED = ("confirmed", "corrected", "rejected")  # human decisions survive a re-parse
FLAG_PREFIX = "parse:"
INTEG_PREFIX = "integ-"  # parser_version prefix of rows written by taxai.integrations importers
YEAR_BLOCKING = {"form26as"}  # wrong-year import blocked outright; other year-bearing types go to review


def _pages_from_state(state) -> list[dict] | None:
    pages = state.get("pages")
    if pages is None:
        return None
    out = []
    for p in pages:
        if isinstance(p, dict):
            out.append(p)
        else:  # ORM Page rows
            out.append({"page_no": p.page_no, "width": p.width, "height": p.height, "text": p.text, "words": p.words})
    return out


def _ensure_pages(db, doc: Document, pages: list[dict]) -> None:
    """Stage 20 normally stores pages; when it has not, keep ours so evidence links can be rendered."""
    have = db.scalar(select(Page.id).where(Page.document_id == doc.id).limit(1))
    if have is None:
        for p in pages:
            db.add(Page(firm_id=doc.firm_id, document_id=doc.id, page_no=int(p["page_no"]), width=float(p["width"]),
                        height=float(p["height"]), text=p.get("text") or "", words=p.get("words") or [], ocr=False))
    if doc.page_count is None:
        doc.page_count = len(pages)


def period_check(doc_type: str, res: ParseResult, eng: Engagement) -> str | None:
    """Return a blocking reason, or None. Non-blocking problems are added to res.warnings."""
    fy = eng.financial_year
    if doc_type in ("form26as", "ais", "tis", "form16"):
        dfy = res.value("financial_year")
        if dfy is None:
            ay = res.value("assessment_year")
            if ay:
                from taxai.parsers.money import ay_to_fy
                dfy = ay_to_fy(ay)
            elif res.value("tax_year"):
                dfy = res.value("tax_year")
        label = {"form26as": "Form 168" if res.value("form_variant") == "form168" else "Form 26AS", "ais": "AIS",
                 "tis": "TIS", "form16": "Form 16"}[doc_type]
        if dfy is None:
            res.warn("period_unverified", f"{label} period (financial / assessment / tax year) not found; check before use")
            return None
        if dfy != fy:
            msg = (f"{label} is for financial year {dfy} but this engagement is FY {fy}; "
                   f"import blocked so prior/next-year entries are not mapped into this year. "
                   f"Upload it to the FY {dfy} engagement or provide the FY {fy} statement.")
            if doc_type in YEAR_BLOCKING:
                return f"wrong_year: {msg}"
            res.warn("period_mismatch", msg)
            for k in ("financial_year", "assessment_year", "tax_year"):
                res.downgrade(k, 0.3)
        variant = res.value("form_variant")
        if doc_type == "form26as" and variant:
            want = "form168" if eng.tax_law == "ITA2025" else "form26as"
            if variant != want:
                res.warn("period_mismatch", f"{label} format is not the statement form for {eng.tax_law} (expected {want})")
    elif doc_type == "gstr2b":
        rp = res.value("return_period")
        if rp:
            y, m = int(rp[:4]), int(rp[5:7])
            from datetime import date
            if fy_of(date(y, m, 1)) != fy:
                res.warn("period_mismatch", f"GSTR-2B return period {rp} is outside FY {fy}")
    elif doc_type in ("bank_statement", "ledger"):
        start, end = fy_bounds(fy)
        pf, pt = res.value("period_from"), res.value("period_to")
        if pf and pt and (pt < start or pf > end):
            res.warn("period_mismatch", f"statement period {pf}..{pt} does not overlap FY {fy}")
    return None


def _ais_cross_check(db, doc: Document, res: ParseResult) -> None:
    """F-020: reconcile an AIS detail import against an AIS summary download in the same engagement (either order)."""
    others = db.scalars(select(Document).where(Document.engagement_id == doc.engagement_id, Document.id != doc.id,
                                               Document.doc_type == "ais",
                                               Document.status.notin_(("rejected", "duplicate")))).all()
    if not others:
        return
    mine_detail = {}
    for t in res.transactions:
        mine_detail[t.section] = mine_detail.get(t.section, 0) + t.amount_paise
    mine_summary = {f.field_key[8:]: f.value_paise for f in res.fields if f.field_key.startswith("summary.")}
    for o in others:
        o_txn = db.scalars(select(Transaction).where(Transaction.document_id == o.id)).all()
        o_sum = {f.field_key[8:]: f.value_paise for f in db.scalars(select(ExtractedField).where(
            ExtractedField.document_id == o.id, ExtractedField.field_key.like("summary.%")))}
        if res.transactions and o_sum and not o_txn:  # we are detail, other is summary-only
            pairs = (o_sum, mine_detail)
        elif not res.transactions and mine_summary and o_txn:  # we are summary, other is detail
            det = {}
            for t in o_txn:
                det[t.section] = det.get(t.section, 0) + t.amount_paise
            pairs = (mine_summary, det)
        else:
            continue
        summ, det = pairs
        for code in sorted(set(summ) | set(det)):
            if summ.get(code) != det.get(code):
                res.warn("summary_mismatch", f"{code}: AIS summary '{o.original_filename if summ is o_sum else doc.original_filename}'"
                                             f" shows {(summ.get(code) or 0) / 100:.2f}, detail rows total "
                                             f"{(det.get(code) or 0) / 100:.2f}")


@stage(60, "parse")
def parse_stage(db, doc: Document, state: dict) -> None:
    from taxai.storage import store
    data = state.get("data")
    if data is None:
        data = store().get(doc.storage_key)
    pages = _pages_from_state(state)
    if pages is None and doc.mime == "application/pdf":
        from taxai.sandbox import SandboxError, run
        try:
            out = run("pdf_extract", data)
        except SandboxError as e:
            raise Reject(f"could not read PDF: {e}"[:500])
        pages = out["pages"]
        state["pages"] = pages
        state.setdefault("pdf_meta", {"metadata": out.get("metadata"), "is_incremental": out.get("is_incremental")})
        _ensure_pages(db, doc, pages)

    if db.scalar(select(Transaction.id).where(Transaction.document_id == doc.id,
                                              Transaction.parser_version.startswith(INTEG_PREFIX)).limit(1)):
        state["parse"] = {"doc_type": doc.doc_type, "skipped": True, "reason": "integration_import"}
        return  # an integration importer owns this document's rows

    doc_type = doc.doc_type
    if not doc_type or doc_type == "unknown":
        dt, score = registry.best(doc.original_filename, doc.mime, data, pages)
        if dt:
            doc.doc_type, doc.doc_type_confidence = dt, score
            doc_type = dt
    if doc_type not in registry.PARSERS:
        state["parse"] = {"doc_type": doc_type, "skipped": True}
        return

    eng = db.get(Engagement, doc.engagement_id)
    res = registry.parse(doc_type, doc.original_filename, doc.mime, data, pages,
                         context={"financial_year": eng.financial_year, "tax_law": eng.tax_law})
    if res.doc_type and res.doc_type != doc_type and doc_type in ("purchase_register", "sales_register"):
        doc.doc_type = doc_type = res.doc_type
    block = period_check(doc_type, res, eng)

    # idempotent replace of derived rows (human-reviewed fields are kept)
    reviewed = {f.field_key for f in db.scalars(select(ExtractedField).where(
        ExtractedField.document_id == doc.id, ExtractedField.status.in_(REVIEWED)))}
    db.execute(delete(ExtractedField).where(ExtractedField.document_id == doc.id, ExtractedField.status.notin_(REVIEWED)))
    db.execute(delete(Transaction).where(Transaction.document_id == doc.id,
                                         or_(Transaction.parser_version.is_(None),
                                             Transaction.parser_version.notlike(INTEG_PREFIX + "%"))))
    _set_flags(doc, res.warnings + ([block] if block else []))
    if block:
        state["parse"] = {"doc_type": doc_type, "blocked": block, "warnings": res.warnings}
        raise Reject(block)

    needs_review = False
    for f in res.fields:
        if f.field_key in reviewed:
            continue
        low = f.critical and f.confidence < REVIEW_THRESHOLD
        needs_review |= low
        db.add(ExtractedField(firm_id=doc.firm_id, document_id=doc.id, field_key=f.field_key[:80], data_type=f.data_type,
                              value_text=f.value_text, value_paise=f.value_paise, value_date=f.value_date,
                              confidence=f.confidence, critical=f.critical, page_no=f.page_no, bbox=f.bbox,
                              snippet=f.snippet, extractor="parser" if f.extractor == "rules" else f.extractor[:40],
                              parser_version=res.parser_version, status="needs_review" if low else "auto"))
    newer_exists = db.scalar(select(Document.id).where(Document.version_of == doc.id,
                                                       Document.status.notin_(("rejected",))).limit(1)) is not None
    for t in res.transactions:
        extra = dict(t.extra)
        if t.snippet:
            extra["snippet"] = t.snippet
        extra["parser"] = res.parser
        db.add(Transaction(firm_id=doc.firm_id, engagement_id=doc.engagement_id, entity_id=doc.entity_id,
                           document_id=doc.id, source_kind=t.source_kind, row_index=t.row_index, txn_date=t.txn_date,
                           description=t.description or "", amount_paise=t.amount_paise, direction=t.direction,
                           balance_paise=t.balance_paise, counterparty=(t.counterparty or None) and t.counterparty[:300],
                           reference=(t.reference or None) and t.reference[:120], tax_id=(t.tax_id or None) and t.tax_id[:20],
                           section=(t.section or None) and t.section[:20], tax_paise=t.tax_paise,
                           account_code=t.account_code, extra=extra, page_no=t.page_no, bbox=t.bbox,
                           parser_version=res.parser_version, superseded=newer_exists))
    if doc.version_of:  # F-013: a revised version replaces the older document's rows, never adds to them
        db.execute(update(Transaction).where(Transaction.document_id == doc.version_of).values(superseded=True))
    db.flush()
    if doc_type == "ais":
        _ais_cross_check(db, doc, res)
        _set_flags(doc, res.warnings)

    codes = res.warning_codes()
    if codes & REVIEW_CODES:
        needs_review = True
    critical_missing = [k for k, crit in registry.expected_fields(doc_type).items()
                        if crit and res.field(k) is None and k not in reviewed]
    if needs_review:
        state["needs_review"] = True
    state["parse"] = {"doc_type": doc_type, "parser": res.parser, "parser_version": res.parser_version,
                      "field_count": len(res.fields), "transaction_count": len(res.transactions),
                      "warnings": res.warnings, "missing_fields": critical_missing}
    state["missing_fields"] = critical_missing
    state["parse_result"] = res


def _set_flags(doc: Document, warnings: list[str]) -> None:
    keep = [f for f in (doc.quality_flags or []) if not str(f).startswith(FLAG_PREFIX)]
    doc.quality_flags = keep + [f"{FLAG_PREFIX}{w}"[:500] for w in warnings]


@stage(65, "normalize")
def normalize_stage(db, doc: Document, state: dict) -> None:
    for t in db.scalars(select(Transaction).where(Transaction.document_id == doc.id)):
        v = normalize_txn_values(t.source_kind, t.description, t.counterparty, t.reference, t.tax_id, t.extra)
        if (v["counterparty"], v["reference"], v["tax_id"], v["extra"]) != (t.counterparty, t.reference, t.tax_id, t.extra):
            t.counterparty, t.reference, t.tax_id, t.extra = v["counterparty"], v["reference"], v["tax_id"], v["extra"]
    for f in db.scalars(select(ExtractedField).where(ExtractedField.document_id == doc.id,
                                                     ExtractedField.data_type == "id",
                                                     ExtractedField.status.notin_(REVIEWED))):
        if not any(k in f.field_key for k in ("pan", "tan", "gstin")):
            continue
        nid, _ = tax_id(f.value_text)
        if nid and nid != f.value_text:
            f.value_text = nid


_ = uuid
