"""F-035: AI transaction coding suggestions from the firm's OWN approved codings.

- Few-shot examples come only from this firm's transactions that a person has coded
  (`transactions.account_code` is only ever written by a human: PATCH /transactions or the apply
  endpoint below). Queried with an explicit firm filter on top of RLS: never cross-tenant.
- A suggestion may only use an account code that already exists in those examples.
- Suggestions are stored as `pending`; nothing is posted until a reviewer approves, rejects or
  corrects them (bulk supported).
"""
import json
import uuid
from datetime import datetime, timezone

from rapidfuzz import fuzz
from sqlalchemy import delete, select

from taxai import audit
from taxai.ai import gateway
from taxai.ai.gateway import AIResult
from taxai.copilot.common import evidence_from_messages, evidence_message
from taxai.copilot.models import CodingSuggestion
from taxai.models import Transaction

MAX_EXAMPLES = 200
MAX_TARGETS = 100

SYSTEM = (
    "Suggest a ledger account code for each target bank/ledger transaction, using ONLY the firm's approved example "
    "codings. Choose codes from the examples' codes only. Give a confidence between 0 and 1 and a short reason that "
    "refers to the similar example. If nothing fits, omit the transaction. Suggestions are reviewed by a person."
)
SCHEMA = {"type": "object", "properties": {"suggestions": {"type": "array", "items": {"type": "object", "properties": {
    "txn": {"type": "string"}, "account_code": {"type": "string"}, "confidence": {"type": "number"},
    "reason": {"type": "string"}}, "required": ["txn", "account_code", "confidence", "reason"]}}},
    "required": ["suggestions"]}


class NoExamples(Exception):
    pass


def _examples(db, firm_id) -> list[dict]:
    rows = db.scalars(select(Transaction).where(Transaction.firm_id == firm_id, Transaction.account_code.is_not(None),
                                                Transaction.superseded.is_(False))
                      .order_by(Transaction.txn_date.desc().nullslast()).limit(MAX_EXAMPLES * 3))
    out, seen = [], set()
    for t in rows:
        key = ((t.description or "").lower().strip(), t.account_code)
        if key in seen:
            continue
        seen.add(key)
        out.append({"description": t.description, "counterparty": t.counterparty, "direction": t.direction,
                    "account_code": t.account_code})
        if len(out) >= MAX_EXAMPLES:
            break
    return out


def suggest(db, firm_id, engagement, actor_id, txn_ids: list[uuid.UUID] | None = None) -> list[dict]:
    q = select(Transaction).where(Transaction.engagement_id == engagement.id, Transaction.account_code.is_(None),
                                  Transaction.superseded.is_(False))
    if txn_ids:
        q = q.where(Transaction.id.in_(txn_ids))
    targets = list(db.scalars(q.order_by(Transaction.txn_date, Transaction.row_index).limit(MAX_TARGETS)))
    if not targets:
        return []
    examples = _examples(db, firm_id)
    if not examples:
        raise NoExamples("no approved codings in this firm yet; code a few transactions first")
    codes = {e["account_code"] for e in examples}
    labels = {f"T{n + 1}": t for n, t in enumerate(targets)}
    payload = {"examples": examples,
               "targets": [{"txn": lbl, "description": t.description, "counterparty": t.counterparty,
                            "direction": t.direction} for lbl, t in labels.items()]}
    res = gateway.complete(firm_id, "coding", system=SYSTEM, schema=SCHEMA, db=db,
                           messages=evidence_message("Suggest account codes.", payload))
    db.execute(delete(CodingSuggestion).where(CodingSuggestion.txn_id.in_([t.id for t in targets]),
                                              CodingSuggestion.status == "pending"))
    out = []
    for s in (res.data or {}).get("suggestions", []):
        t = labels.get(s.get("txn"))
        code = (s.get("account_code") or "").strip()
        if t is None or code not in codes:
            continue  # unknown target, or a code the firm has never approved
        try:
            conf = max(0.0, min(1.0, float(s.get("confidence", 0))))
        except (TypeError, ValueError):
            conf = 0.0
        cs = CodingSuggestion(firm_id=firm_id, engagement_id=engagement.id, txn_id=t.id, suggested_code=code,
                              confidence=round(conf, 3), reason=(s.get("reason") or "")[:1000],
                              amount_paise=t.amount_paise, examples_used=len(examples), model=res.model,
                              route=res.route, created_by=actor_id)
        db.add(cs)
        labels.pop(s["txn"])  # one suggestion per transaction
        out.append(cs)
    db.flush()
    audit.record(db, firm_id, actor_id, "coding.suggested", "engagement", engagement.id,
                 after={"suggestions": len(out), "targets": len(targets), "route": res.route})
    return [suggestion_out(cs, db.get(Transaction, cs.txn_id)) for cs in out]


def suggestion_out(cs: CodingSuggestion, t: Transaction | None) -> dict:
    return {"id": str(cs.id), "txn_id": str(cs.txn_id), "description": t.description if t else None,
            "txn_date": t.txn_date.isoformat() if t and t.txn_date else None, "amount_paise": cs.amount_paise,
            "direction": t.direction if t else None, "suggested_code": cs.suggested_code,
            "confidence": cs.confidence, "reason": cs.reason, "status": cs.status, "final_code": cs.final_code,
            "route": cs.route, "draft": cs.status == "pending"}


def apply(db, firm_id, actor_id, items: list[dict], can_see) -> dict:
    """items: [{txn_id, account_code, accept}]. accept=false rejects; accept=true posts the (possibly corrected) code."""
    results = []
    counts = {"approved": 0, "corrected": 0, "rejected": 0}
    now = datetime.now(timezone.utc)
    for it in items:
        t = db.get(Transaction, it["txn_id"])
        if t is None or not can_see(t.engagement_id):
            raise LookupError(f"transaction {it['txn_id']} not found")
        cs = db.scalar(select(CodingSuggestion).where(CodingSuggestion.txn_id == t.id,
                                                      CodingSuggestion.status == "pending")
                       .order_by(CodingSuggestion.created_at.desc()).limit(1))
        if not it["accept"]:
            if cs is None:
                raise LookupError(f"no pending suggestion for transaction {t.id}")
            cs.status, cs.reviewed_by, cs.reviewed_at = "rejected", actor_id, now
            counts["rejected"] += 1
            audit.record(db, firm_id, actor_id, "coding.rejected", "transaction", t.id,
                         before={"suggested_code": cs.suggested_code})
            results.append({"txn_id": str(t.id), "status": "rejected", "account_code": t.account_code})
            continue
        code = (it.get("account_code") or (cs.suggested_code if cs else "")).strip()
        if not code:
            raise ValueError(f"account_code required for transaction {t.id}")
        before = t.account_code
        t.account_code = code
        status = "approved" if cs is not None and code == cs.suggested_code else "corrected"
        if cs is not None:
            cs.status, cs.final_code, cs.reviewed_by, cs.reviewed_at = status, code, actor_id, now
        counts[status] += 1
        audit.record(db, firm_id, actor_id, f"coding.{status}", "transaction", t.id,
                     before={"account_code": before},
                     after={"account_code": code, "suggested_code": cs.suggested_code if cs else None})
        results.append({"txn_id": str(t.id), "status": status, "account_code": code})
    return {**counts, "results": results}


def offline_coding(system, messages, schema, documents) -> AIResult:
    """Nearest approved example by fuzzy text similarity; confidence = similarity."""
    ev = evidence_from_messages(messages)
    examples = ev.get("examples", [])
    out = []
    for t in ev.get("targets", []):
        text_ = f"{t.get('description') or ''} {t.get('counterparty') or ''}".strip().lower()
        best, best_score = None, 0.0
        for e in examples:
            etext = f"{e.get('description') or ''} {e.get('counterparty') or ''}".strip().lower()
            score = fuzz.token_set_ratio(text_, etext) / 100.0
            if e.get("direction") == t.get("direction"):
                score = min(1.0, score + 0.02)
            if score > best_score:
                best, best_score = e, score
        if best is not None and best_score >= 0.5:
            out.append({"txn": t["txn"], "account_code": best["account_code"], "confidence": round(best_score, 2),
                        "reason": f"Similar to approved example '{best.get('description')}' coded "
                                  f"{best['account_code']}."})
    data = {"suggestions": out}
    return AIResult(text=json.dumps(data), data=data, model="offline-similarity")


gateway.register_offline("coding", offline_coding)
