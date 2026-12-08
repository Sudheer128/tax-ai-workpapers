"""Does this engagement have the data a workpaper template needs?

Each schedule block draws rows from transactions (by source_kind / doc_type) or extracted fields (by doc_type /
field_key). A template whose schedules would all be empty is refused with the documents it needs, instead of
producing an empty workbook; partly empty templates are allowed and list their empty sections.
"""
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from taxai.models import Document, Engagement, ExtractedField, Transaction
from taxai.workpapers.inputs import EXCLUDED_DOC_STATUSES

SOURCE_LABELS = {
    "bank": "bank statement", "ledger": "books / ledger", "ais": "AIS", "tis": "TIS", "26as": "Form 26AS",
    "form16": "Form 16", "gstr2b": "GSTR-2B", "purchase": "purchase register", "sales": "sales register",
    "invoice": "invoices", "salary_slip": "salary slips", "rent_receipt": "rent receipts",
    "capital_gains": "capital gains statement",
}
DOC_LABELS = {"bank_statement": "bank statement", "form26as": "Form 26AS", "form16": "Form 16", "ais": "AIS",
              "tis": "TIS", "gstr2b": "GSTR-2B", "purchase_register": "purchase register",
              "sales_register": "sales register"}


def _label(values: list[str], labels: dict[str, str]) -> str:
    return " or ".join(labels.get(v, v.replace("_", " ")) for v in values)


def _schedules(tpl: dict):
    for sheet in tpl.get("sheets", []):
        for block in sheet.get("blocks", []):
            if block.get("type") == "schedule":
                yield block


def applies(tpl: dict, engagement_type: str) -> bool:
    """Template engagement types are base types ("income_tax"); engagements may use a variant ("income_tax_business")."""
    types = tpl.get("engagement_types") or []
    return not types or any(engagement_type == t or engagement_type.startswith(t + "_") for t in types)


def check(db: Session, eng: Engagement, tpl: dict) -> dict:
    docs = select(Document.id).where(Document.engagement_id == eng.id,
                                      Document.status.not_in(EXCLUDED_DOC_STATUSES))
    sections = []
    for block in _schedules(tpl):
        f = block.get("filter") or {}
        if block.get("source") == "fields":
            q = (select(func.count()).select_from(ExtractedField).join(Document, Document.id == ExtractedField.document_id)
                 .where(ExtractedField.document_id.in_(docs), ExtractedField.status != "rejected"))
            if f.get("doc_type"):
                q = q.where(Document.doc_type.in_(f["doc_type"]))
            if f.get("field_key"):
                q = q.where(ExtractedField.field_key.in_(f["field_key"]))
            needs = _label(f.get("doc_type") or [], DOC_LABELS) or "extracted fields"
        else:
            q = (select(func.count()).select_from(Transaction).join(Document, Document.id == Transaction.document_id)
                 .where(Transaction.engagement_id == eng.id, Transaction.superseded.is_(False),
                        Transaction.document_id.in_(docs)))
            if f.get("source_kind"):
                q = q.where(Transaction.source_kind.in_(f["source_kind"]))
            if f.get("doc_type"):
                q = q.where(Document.doc_type.in_(f["doc_type"]))
            needs = (_label(f.get("source_kind") or [], SOURCE_LABELS) or _label(f.get("doc_type") or [], DOC_LABELS)
                     or "transactions")
        sections.append({"id": block.get("id"), "title": block.get("title") or block.get("id"), "rows": db.scalar(q) or 0,
                         "needs": needs})
    empty = [s for s in sections if not s["rows"]]
    ready = not sections or len(empty) < len(sections)
    missing = list(dict.fromkeys(s["needs"] for s in empty))
    return {"ready": ready, "applies": applies(tpl, eng.engagement_type), "missing": missing,
            "empty_sections": [s["title"] for s in empty], "sections": sections}
