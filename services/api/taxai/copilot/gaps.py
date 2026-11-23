"""F-033 missing-evidence suggestions and AI-06 checklist advice + F-043 outreach drafts.

A "gap" is an unresolved evidence need: an OPEN reconciliation exception, or a REQUIRED checklist
item that is still missing. Waived and received items are never gaps (AI-06: waived items respected).
Every suggestion must map to a gap; anything the model returns for an unknown gap is discarded.
"""
import json

from sqlalchemy import select

from taxai import audit
from taxai.ai import gateway, grounding
from taxai.ai.gateway import AIResult, AIUnavailable
from taxai.copilot.common import evidence_from_messages, evidence_message
from taxai.models import ChecklistItem, Client, Engagement, Membership, OutboxMessage, ReconException, User

DOC_HINTS = {
    "form16": ("Form 16 (Part A and Part B) from the employer", ["form16"]),
    "form26as": ("Form 26AS downloaded from the income-tax e-filing portal", ["form26as"]),
    "ais": ("Annual Information Statement (AIS) from the e-filing portal", ["ais"]),
    "tis": ("Taxpayer Information Summary (TIS) from the e-filing portal", ["tis"]),
    "bank_statement": ("Bank statements for every account for the full financial year", ["bank_statement"]),
    "ledger": ("Books of account / ledger export for the year", ["ledger"]),
    "gstr2b": ("GSTR-2B statements for each month from the GST portal", ["gstr2b"]),
    "purchase_register": ("Purchase register for the period", ["purchase_register"]),
    "sales_register": ("Sales register for the period", ["sales_register"]),
    "capital_gains": ("Capital gains statement from the broker / registrar", ["capital_gains"]),
    "rent_receipt": ("Rent receipts and landlord PAN (if rent exceeds the reporting limit)", ["rent_receipt"]),
    "investment_proof": ("Proofs for claimed deductions (e.g. 80C, 80D)", ["investment_proof"]),
    "salary_slip": ("Salary slips for the year", ["salary_slip"]),
    "invoice": ("Invoices supporting the entries", ["invoice"]),
}

EXC_HINTS = {
    "missing_in_books": ("Voucher or invoice for the bank entry of {amount} dated {date}", ["invoice", "ledger"]),
    "missing_in_source": ("Bank statement showing the book entry of {amount} dated {date} (or the next month's "
                          "statement if it is a timing difference)", ["bank_statement"]),
    "amount_mismatch": ("Document explaining the difference on the entry of {amount} (bank charges advice, TDS "
                        "certificate or credit note)", ["bank_statement", "invoice"]),
    "ambiguous_match": ("Reference or invoice numbers to identify which entry of {amount} matches", ["invoice"]),
    "duplicate": ("Original voucher to confirm whether the entry of {amount} is a duplicate", ["invoice"]),
}


def _exc_desc(db, e: ReconException) -> dict:
    from taxai.models import Transaction
    t = db.get(Transaction, e.left_txn_id or e.right_txn_id) if (e.left_txn_id or e.right_txn_id) else None
    return {"amount": grounding.rupees(e.amount_paise),
            "date": t.txn_date.isoformat() if t is not None and t.txn_date else "n/a",
            "description": t.description if t is not None else ""}


def gaps(db, engagement: Engagement) -> list[dict]:
    out = []
    excs = db.scalars(select(ReconException).where(ReconException.engagement_id == engagement.id,
                                                   ReconException.status == "open")
                      .order_by(ReconException.created_at, ReconException.id))
    for e in excs:
        d = _exc_desc(db, e)
        hint, types = EXC_HINTS.get(e.kind, ("Supporting document for the entry of {amount} dated {date}", ["invoice"]))
        out.append({"type": "exception", "ref_id": str(e.id), "kind": e.kind, "severity": e.severity,
                    "label": f"{e.kind.replace('_', ' ')} of {d['amount']} ({d['date']}) {d['description']}".strip(),
                    "rule_suggestion": hint.format(**d), "document_types": types})
    items = db.scalars(select(ChecklistItem).where(ChecklistItem.engagement_id == engagement.id,
                                                   ChecklistItem.required.is_(True),
                                                   ChecklistItem.status == "missing")
                       .order_by(ChecklistItem.label))
    for i in items:
        hint, types = DOC_HINTS.get(i.code, (f"{i.label}", [i.code]))
        out.append({"type": "checklist", "ref_id": str(i.id), "kind": i.code, "label": i.label,
                    "rule_suggestion": f"{hint} for FY {engagement.financial_year}", "document_types": types})
    for n, g in enumerate(out):
        g["gap_label"] = f"G{n + 1}"
    return out


SUGGEST_SYSTEM = (
    "You help a chartered accountant chase missing evidence. For each listed gap (G1, G2, ...) suggest the specific "
    "supporting document to request. Only use the gaps given; do not invent gaps, amounts or dates."
)
SUGGEST_SCHEMA = {"type": "object", "properties": {"suggestions": {"type": "array", "items": {"type": "object", "properties": {
    "gap": {"type": "string"}, "suggestion": {"type": "string"},
    "document_types": {"type": "array", "items": {"type": "string"}}}, "required": ["gap", "suggestion", "document_types"]}}},
    "required": ["suggestions"]}


def _public_gap(g: dict) -> dict:
    return {"type": g["type"], "id": g["ref_id"], "kind": g["kind"], "label": g["label"]}


def evidence_suggestions(db, firm_id, engagement: Engagement) -> list[dict]:
    gs = gaps(db, engagement)
    if not gs:
        return []
    by_label = {g["gap_label"]: g for g in gs}
    payload = {"financial_year": engagement.financial_year,
               "gaps": [{"gap": g["gap_label"], "type": g["type"], "kind": g["kind"], "label": g["label"],
                         "rule_suggestion": g["rule_suggestion"]} for g in gs]}
    out: list[dict] = []
    try:
        res = gateway.complete(firm_id, "evidence_suggest", system=SUGGEST_SYSTEM, schema=SUGGEST_SCHEMA, db=db,
                               messages=evidence_message("Suggest the evidence to request.", payload))
        allowed = grounding.number_set(json.dumps(payload, ensure_ascii=False))
        for s in (res.data or {}).get("suggestions", []):
            g = by_label.get(s.get("gap"))
            if g is None or not s.get("suggestion") or grounding.unsupported_numbers(s["suggestion"], allowed):
                continue  # not mapped to an unresolved gap, or invents numbers
            out.append({"gap": _public_gap(g), "suggestion": s["suggestion"],
                        "document_types": [t for t in s.get("document_types", []) if isinstance(t, str)][:5],
                        "source": "ai", "route": res.route, "draft": True})
    except AIUnavailable:
        pass
    covered = {s["gap"]["id"] for s in out}
    for g in gs:  # deterministic suggestion for any gap the model skipped
        if g["ref_id"] not in covered:
            out.append({"gap": _public_gap(g), "suggestion": g["rule_suggestion"], "document_types": g["document_types"],
                        "source": "rule", "draft": True})
    return out


def offline_suggest(system, messages, schema, documents) -> AIResult:
    ev = evidence_from_messages(messages)
    data = {"suggestions": [{"gap": g["gap"], "suggestion": g["rule_suggestion"], "document_types": []}
                            for g in ev.get("gaps", [])]}
    return AIResult(text=json.dumps(data), data=data, model="offline-rules")


# ---------------------------------------------------------------- AI-06 checklist advice

ADVICE_SYSTEM = (
    "You advise a chartered accountant on the missing checklist items for a client engagement. For each item (C1, "
    "C2, ...) give one short, specific sentence on what to obtain and from whom. Do not mention waived items."
)
ADVICE_SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
    "item": {"type": "string"}, "advice": {"type": "string"}}, "required": ["item", "advice"]}}}, "required": ["items"]}


def _checklist(db, engagement):
    items = list(db.scalars(select(ChecklistItem).where(ChecklistItem.engagement_id == engagement.id)
                            .order_by(ChecklistItem.label)))
    missing = [i for i in items if i.status == "missing" and i.required]
    waived = [i for i in items if i.status == "waived"]
    return items, missing, waived


def _rule_advice(i: ChecklistItem, fy: str) -> str:
    hint = DOC_HINTS.get(i.code, (i.label, []))[0]
    return f"Request: {hint} for FY {fy}."


def checklist_advice(db, firm_id, engagement: Engagement) -> dict:
    items, missing, waived = _checklist(db, engagement)
    labels = {f"C{n + 1}": i for n, i in enumerate(missing)}
    advice = {lbl: (_rule_advice(i, engagement.financial_year), "rule") for lbl, i in labels.items()}
    route = None
    if missing:
        payload = {"financial_year": engagement.financial_year,
                   "missing": [{"item": lbl, "label": i.label, "code": i.code} for lbl, i in labels.items()]}
        try:
            res = gateway.complete(firm_id, "checklist_advice", system=ADVICE_SYSTEM, schema=ADVICE_SCHEMA, db=db,
                                   messages=evidence_message("Advise on the missing items.", payload))
            allowed = grounding.number_set(json.dumps(payload))
            waived_labels = [w.label.lower() for w in waived]
            for a in (res.data or {}).get("items", []):
                txt = a.get("advice", "")
                if a.get("item") in labels and txt and not grounding.unsupported_numbers(txt, allowed) \
                        and not any(w in txt.lower() for w in waived_labels):
                    advice[a["item"]] = (txt, "ai")
            route = res.route
        except AIUnavailable:
            pass
    return {
        "missing": [{"id": str(i.id), "code": i.code, "label": i.label, "advice": advice[lbl][0], "source": advice[lbl][1]}
                    for lbl, i in labels.items()],
        "waived": [{"id": str(i.id), "code": i.code, "label": i.label, "reason": i.waived_reason} for i in waived],
        "received_count": sum(1 for i in items if i.status == "received"),
        "route": route, "draft": True,
    }


def offline_advice(system, messages, schema, documents) -> AIResult:
    ev = evidence_from_messages(messages)
    data = {"items": [{"item": m["item"], "advice": f"Request: {DOC_HINTS.get(m['code'], (m['label'], []))[0]} "
                                                    f"for FY {ev.get('financial_year')}."} for m in ev.get("missing", [])]}
    return AIResult(text=json.dumps(data), data=data, model="offline-rules")


# ---------------------------------------------------------------- F-043 outreach draft (never sent)

OUTREACH_SYSTEM = (
    "Draft a short, polite follow-up message from a chartered-accountancy firm to its client asking for the listed "
    "missing documents. Name every listed document specifically. Do not ask for anything else, do not include "
    "amounts, and do not promise deadlines. The firm will review the draft before it is sent."
)
OUTREACH_SCHEMA = {"type": "object", "properties": {"subject": {"type": "string"}, "body": {"type": "string"}},
                   "required": ["subject", "body"]}


class NothingToChase(Exception):
    pass


class NoRecipient(Exception):
    pass


def _client_recipient(db, engagement) -> str | None:
    row = db.execute(select(User.email).join(Membership, Membership.user_id == User.id)
                     .where(Membership.client_id == engagement.client_id, Membership.role == "client")
                     .order_by(Membership.created_at)).first()
    return row[0] if row else None


def _rule_body(client_name: str, fy: str, items: list[ChecklistItem]) -> tuple[str, str]:
    lines = "\n".join(f"- {i.label}: {DOC_HINTS.get(i.code, (i.label, []))[0]}" for i in items)
    return (f"Documents needed for FY {fy}",
            f"Dear {client_name},\n\nTo complete your FY {fy} work we still need the following:\n{lines}\n\n"
            "You can upload them through the client portal. Thank you.")


def outreach_draft(db, firm_id, actor_id, engagement: Engagement, item_ids: list[str] | None,
                   channel: str, recipient: str | None) -> dict:
    _, missing, waived = _checklist(db, engagement)
    waived_ids = {str(i.id) for i in waived}
    skipped_waived = [i for i in (item_ids or []) if i in waived_ids]
    chosen = [i for i in missing if not item_ids or str(i.id) in set(item_ids)]
    if not chosen:
        raise NothingToChase("no missing (non-waived) checklist items to follow up")
    recipient = recipient or _client_recipient(db, engagement)
    if not recipient:
        raise NoRecipient("no recipient given and no client portal user for this client")
    client = db.get(Client, engagement.client_id)
    subject, body = _rule_body(client.name if client else "Client", engagement.financial_year, chosen)
    source, route = "rule", None
    payload = {"client_name": client.name if client else "Client", "financial_year": engagement.financial_year,
               "documents": [{"label": i.label, "detail": DOC_HINTS.get(i.code, (i.label, []))[0]} for i in chosen]}
    try:
        res = gateway.complete(firm_id, "outreach", system=OUTREACH_SYSTEM, schema=OUTREACH_SCHEMA, db=db,
                               messages=evidence_message("Draft the follow-up.", payload))
        d = res.data or {}
        b, s = d.get("body", ""), d.get("subject", "")
        allowed = grounding.number_set(json.dumps(payload))
        specific = all(i.label.lower() in b.lower() for i in chosen)
        mentions_waived = any(w.label.lower() in b.lower() for w in waived)
        if b and s and specific and not mentions_waived and not grounding.unsupported_numbers(b + " " + s, allowed):
            subject, body, source = s, b, "ai"
        route = res.route
    except AIUnavailable:
        pass
    msg = OutboxMessage(firm_id=firm_id, engagement_id=engagement.id, channel=channel, recipient=recipient,
                        subject=subject[:300], body=body, status="draft", drafted_by_ai=True)
    db.add(msg)
    db.flush()
    audit.record(db, firm_id, actor_id, "outbox.ai_drafted", "outbox_message", msg.id,
                 after={"engagement_id": str(engagement.id), "items": [str(i.id) for i in chosen], "channel": channel,
                        "source": source})
    return {"outbox_message": {"id": str(msg.id), "status": msg.status, "drafted_by_ai": True, "channel": channel,
                               "recipient": recipient, "subject": msg.subject, "body": msg.body},
            "items": [{"id": str(i.id), "label": i.label} for i in chosen],
            "skipped_waived": skipped_waived, "source": source, "route": route, "draft": True,
            "note": "Draft only. A person must approve it in the outbox before anything is sent."}


def offline_outreach(system, messages, schema, documents) -> AIResult:
    ev = evidence_from_messages(messages)
    lines = "\n".join(f"- {d['label']}: {d['detail']}" for d in ev.get("documents", []))
    data = {"subject": f"Pending documents for FY {ev.get('financial_year')}",
            "body": f"Dear {ev.get('client_name')},\n\nWe are preparing your FY {ev.get('financial_year')} work and "
                    f"still need:\n{lines}\n\nPlease upload them through the client portal. Thank you."}
    return AIResult(text=json.dumps(data), data=data, model="offline-rules")


gateway.register_offline("evidence_suggest", offline_suggest)
gateway.register_offline("checklist_advice", offline_advice)
gateway.register_offline("outreach", offline_outreach)
