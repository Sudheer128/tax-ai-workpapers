"""F-034 / AI-08: review memo draft constrained to verified facts.

Inputs are ONLY resolved/waived exceptions, reviewer-verified fields (confirmed/corrected) and
approved workpapers. Each fact has a label (X1, F1, W1) and a source link. The model writes
statements citing labels; we then:
- drop citations to unknown labels and re-validate each cited source still exists in the DB;
- drop any statement containing a number that is not in its cited facts (no uncited numbers);
The memo is stored as status=draft, approved=false and labelled unapproved.
"""
import json
import uuid

from sqlalchemy import select

from taxai import audit
from taxai.ai import gateway, grounding
from taxai.ai.gateway import AIResult
from taxai.copilot.common import evidence_from_messages, evidence_message
from taxai.copilot.models import ReviewMemo
from taxai.models import Document, ExtractedField, ReconException, Workpaper

LABEL = "AI DRAFT - UNAPPROVED. Requires reviewer sign-off; not a final review memo."

SYSTEM = (
    "Draft a workpaper review memo for a chartered-accountancy reviewer. Use ONLY the facts given. Every statement "
    "that mentions a figure must cite the fact labels (X1, F1, W1, ...) it comes from, and must quote the figure "
    "exactly as written in the fact. Do not compute totals or new figures. Do not state conclusions that the facts "
    "do not support. This is a draft for review."
)
SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string"},
    "sections": {"type": "array", "items": {"type": "object", "properties": {
        "heading": {"type": "string"},
        "statements": {"type": "array", "items": {"type": "object", "properties": {
            "text": {"type": "string"}, "sources": {"type": "array", "items": {"type": "string"}}},
            "required": ["text", "sources"]}}}, "required": ["heading", "statements"]}}},
    "required": ["title", "sections"]}


class NothingVerified(Exception):
    pass


def _field_value(f: ExtractedField) -> str:
    if f.data_type == "money" and f.value_paise is not None:
        return grounding.rupees(f.value_paise)
    if f.data_type == "date" and f.value_date:
        return f.value_date.isoformat()
    return f.value_text or ""


def collect_facts(db, engagement_id: uuid.UUID) -> list[dict]:
    facts: list[dict] = []
    excs = db.scalars(select(ReconException).where(ReconException.engagement_id == engagement_id,
                                                   ReconException.status.in_(("resolved", "waived")))
                      .order_by(ReconException.created_at, ReconException.id))
    for e in excs:
        facts.append({"label": f"X{len([f for f in facts if f['type'] == 'exception']) + 1}", "type": "exception",
                      "id": str(e.id), "url": f"/v1/exceptions/{e.id}",
                      "fact": {"kind": e.kind, "status": e.status, "amount": grounding.rupees(e.amount_paise),
                               "disposition": e.disposition, "reason": e.reason}})
    fields = db.execute(select(ExtractedField, Document).join(Document, Document.id == ExtractedField.document_id)
                        .where(Document.engagement_id == engagement_id, Document.status != "rejected",
                               ExtractedField.status.in_(("confirmed", "corrected")))
                        .order_by(Document.created_at, ExtractedField.field_key)).all()
    for n, (f, d) in enumerate(fields):
        facts.append({"label": f"F{n + 1}", "type": "field", "id": str(f.id), "url": f"/v1/evidence/field/{f.id}",
                      "fact": {"field": f.field_key, "value": _field_value(f), "status": f.status,
                               "document": d.generated_name or d.original_filename, "page": f.page_no}})
    wps = db.scalars(select(Workpaper).where(Workpaper.engagement_id == engagement_id, Workpaper.status == "approved")
                     .order_by(Workpaper.created_at))
    for n, w in enumerate(wps):
        facts.append({"label": f"W{n + 1}", "type": "workpaper", "id": str(w.id), "url": f"/v1/workpapers/{w.id}",
                      "fact": {"template": w.template_code, "template_version": w.template_version,
                               "version": w.version, "status": w.status}})
    return facts


_MODEL_FOR = {"exception": ReconException, "field": ExtractedField, "workpaper": Workpaper}


def _source_exists(db, fact: dict) -> bool:
    obj = db.get(_MODEL_FOR[fact["type"]], uuid.UUID(fact["id"]))
    if obj is None:
        return False
    if fact["type"] == "exception":
        return obj.status in ("resolved", "waived")
    if fact["type"] == "field":
        return obj.status in ("confirmed", "corrected")
    return obj.status == "approved"


def validate(db, data: dict, facts: list[dict]) -> tuple[dict, int]:
    by_label = {f["label"]: f for f in facts}
    exists = {lbl: _source_exists(db, f) for lbl, f in by_label.items()}
    removed = 0
    sections = []
    for sec in data.get("sections", []):
        stmts = []
        for st in sec.get("statements", []):
            txt = (st.get("text") or "").strip()
            srcs = [s for s in dict.fromkeys(st.get("sources", [])) if s in by_label and exists[s]]
            nums = [n for n in grounding.numbers_in(txt) if grounding.significant(n[1])]
            allowed = grounding.number_set(*(json.dumps(by_label[s]["fact"], ensure_ascii=False) for s in srcs))
            if not txt or (nums and (not srcs or grounding.unsupported_numbers(txt, allowed))):
                removed += 1
                continue
            stmts.append({"text": txt, "sources": [{"label": s, "type": by_label[s]["type"], "id": by_label[s]["id"],
                                                    "url": by_label[s]["url"], "validated": True} for s in srcs]})
        if stmts:
            sections.append({"heading": (sec.get("heading") or "").strip() or "Notes", "statements": stmts})
    return {"title": (data.get("title") or "Review memo").strip(), "sections": sections}, removed


def draft_memo(db, firm_id, engagement, actor_id) -> dict:
    facts = collect_facts(db, engagement.id)
    if not facts:
        raise NothingVerified("no resolved exceptions, verified fields or approved workpapers to report on")
    payload = {"engagement": engagement.name, "financial_year": engagement.financial_year,
               "facts": [{"label": f["label"], "type": f["type"], **f["fact"]} for f in facts]}
    res = gateway.complete(firm_id, "memo", system=SYSTEM, schema=SCHEMA, db=db,
                           messages=evidence_message("Draft the review memo.", payload))
    body, removed = validate(db, res.data if isinstance(res.data, dict) else {}, facts)
    if grounding.unsupported_numbers(body["title"], grounding.number_set(json.dumps(payload, ensure_ascii=False))):
        body["title"] = "Review memo"
    content = {**body, "label": LABEL, "status": "draft", "approved": False, "draft": True,
               "removed_statements": removed, "model": res.model, "route": res.route,
               "inputs": {"resolved_exceptions": sum(f["type"] == "exception" for f in facts),
                          "verified_fields": sum(f["type"] == "field" for f in facts),
                          "approved_workpapers": sum(f["type"] == "workpaper" for f in facts)}}
    memo = ReviewMemo(firm_id=firm_id, engagement_id=engagement.id, status="draft", content=content,
                      model=res.model, route=res.route, created_by=actor_id)
    db.add(memo)
    db.flush()
    audit.record(db, firm_id, actor_id, "review_memo.ai_drafted", "review_memo", memo.id,
                 after={"engagement_id": str(engagement.id), "removed_statements": removed})
    return memo_out(memo)


def memo_out(m: ReviewMemo) -> dict:
    return {"id": str(m.id), "engagement_id": str(m.engagement_id), "created_at": m.created_at.isoformat(),
            **m.content}


def offline_memo(system, messages, schema, documents) -> AIResult:
    ev = evidence_from_messages(messages)
    exc, fld, wp = [], [], []
    for f in ev.get("facts", []):
        if f["type"] == "exception":
            exc.append({"text": f"The {f['kind'].replace('_', ' ')} of {f['amount']} was {f['status']}"
                                + (f" ({f['disposition']})" if f.get("disposition") else "")
                                + (f": {f['reason']}" if f.get("reason") else "") + ".", "sources": [f["label"]]})
        elif f["type"] == "field":
            fld.append({"text": f"{f['field'].replace('_', ' ').capitalize()} is {f['value']} as {f['status']} "
                                f"by the reviewer from {f['document']}.", "sources": [f["label"]]})
        else:
            wp.append({"text": f"Workpaper {f['template']} is approved.", "sources": [f["label"]]})
    sections = [s for s in (
        {"heading": "Resolved exceptions", "statements": exc},
        {"heading": "Verified figures", "statements": fld},
        {"heading": "Approved workpapers", "statements": wp}) if s["statements"]]
    data = {"title": f"Review memo - {ev.get('engagement')} (FY {ev.get('financial_year')})", "sections": sections}
    return AIResult(text=json.dumps(data), data=data, model="offline-rules")


gateway.register_offline("memo", offline_memo)
