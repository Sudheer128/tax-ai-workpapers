"""F-032 / AI-04: exception explanations from the deterministic engine's evidence.

The model receives the exception and its evidence rows (labelled E1..En, amounts formatted from
integer paise by us), returns hypotheses + next evidence citing those labels. A numeric-consistency
check rejects any explanation containing a number that is not in the evidence. Amounts on the
exception and transactions are never written by this module.
"""
import hashlib
import json
import uuid
from datetime import datetime, timezone

from taxai.ai import gateway, grounding
from taxai.ai.gateway import AIResult
from taxai.copilot.common import evidence_from_messages, evidence_message
from taxai.models import ReconException, Transaction


class NumericInconsistency(Exception):
    def __init__(self, numbers: list[str]):
        super().__init__(f"explanation contains numbers not present in the evidence: {numbers}")
        self.numbers = numbers


class InvalidExplanation(Exception):
    pass


SYSTEM = (
    "You explain a reconciliation exception for a chartered accountant. Use ONLY the evidence given. Offer "
    "hypotheses (possible reasons), each citing evidence labels such as E1, and list the next documents that would "
    "confirm or reject each hypothesis. Never compute new amounts, never change any amount, and only quote figures "
    "that appear in the evidence. This is a draft for a reviewer."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "hypotheses": {"type": "array", "items": {"type": "object", "properties": {
            "hypothesis": {"type": "string"},
            "evidence": {"type": "array", "items": {"type": "string"}},
            "likelihood": {"type": "string", "enum": ["high", "medium", "low"]},
        }, "required": ["hypothesis", "evidence", "likelihood"]}},
        "next_evidence": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "hypotheses", "next_evidence"],
}


def _candidate_ids(cands) -> list[uuid.UUID]:
    out = []
    for c in cands or []:
        v = c.get("txn_id") or c.get("id") or c.get("right_txn_id") if isinstance(c, dict) else c
        try:
            out.append(uuid.UUID(str(v)))
        except (ValueError, TypeError):
            continue
    return out


def _txn_fact(label: str, role: str, t: Transaction) -> dict:
    f = {"label": label, "role": role, "source": t.source_kind,
         "date": t.txn_date.isoformat() if t.txn_date else None, "description": t.description,
         "amount": grounding.rupees(t.amount_paise), "direction": t.direction}
    for k in ("reference", "counterparty", "tax_id", "section"):
        if getattr(t, k):
            f[k] = getattr(t, k)
    if t.tax_paise is not None:
        f["tax_amount"] = grounding.rupees(t.tax_paise)
    return f


def build_evidence(db, exc: ReconException) -> tuple[dict, dict[str, Transaction]]:
    rows: list[tuple[str, Transaction]] = []
    for role, tid in (("left", exc.left_txn_id), ("right", exc.right_txn_id)):
        if tid and (t := db.get(Transaction, tid)) is not None:
            rows.append((role, t))
    seen = {t.id for _, t in rows}
    for tid in _candidate_ids(exc.candidates):
        if tid not in seen and (t := db.get(Transaction, tid)) is not None:
            rows.append(("candidate", t))
            seen.add(tid)
    labelled = {f"E{i + 1}": t for i, (_, t) in enumerate(rows)}
    facts = [_txn_fact(f"E{i + 1}", role, t) for i, (role, t) in enumerate(rows)]
    ex = {"kind": exc.kind, "severity": exc.severity, "amount": grounding.rupees(exc.amount_paise)}
    by_role = {role: t for role, t in rows}
    if "left" in by_role and "right" in by_role:  # deterministic arithmetic, done here, not by the model
        lt, rt = by_role["left"], by_role["right"]
        ex["difference"] = grounding.rupees(abs(lt.amount_paise - rt.amount_paise))
        if lt.txn_date and rt.txn_date:
            ex["date_gap_days"] = abs((lt.txn_date - rt.txn_date).days)
    return {"exception": ex, "evidence": facts}, labelled


def check_numbers(data: dict, evidence: dict) -> None:
    allowed = grounding.number_set(json.dumps(evidence, ensure_ascii=False))
    texts = [data.get("summary", "")] + [h.get("hypothesis", "") for h in data.get("hypotheses", [])] \
        + list(data.get("next_evidence", []))
    bad = [n for t in texts for n in grounding.unsupported_numbers(t, allowed)]
    if bad:
        raise NumericInconsistency(bad)


def _validate(data: dict, evidence: dict, labelled: dict) -> list[dict]:
    if not data.get("hypotheses"):
        raise InvalidExplanation("explanation had no hypotheses")
    check_numbers(data, evidence)
    hyps = []
    for h in data["hypotheses"]:
        refs = [r for r in h.get("evidence", []) if r in labelled]
        if not refs:
            raise InvalidExplanation("every hypothesis must cite evidence rows")
        hyps.append({"text": h["hypothesis"], "likelihood": h.get("likelihood", "medium"), "citations": refs})
    return hyps


def explain(db, firm_id, exc: ReconException, actor_id) -> dict:
    """A model answer that fails the checks is never shown. When it came from an external model, the reviewer
    gets the rule-based narration instead (with `fallback` saying why); offline failures still raise."""
    evidence, labelled = build_evidence(db, exc)
    if not evidence["evidence"]:
        raise InvalidExplanation("exception has no evidence rows to explain")
    messages = evidence_message("Explain this exception.", evidence)
    res = gateway.complete(firm_id, "explain", system=SYSTEM, schema=SCHEMA, db=db, messages=messages)
    fallback = None
    try:
        hyps = _validate(res.data if isinstance(res.data, dict) else {}, evidence, labelled)
        data = res.data
    except (NumericInconsistency, InvalidExplanation) as err:
        if res.route in ("", "offline"):
            raise
        fallback = {"reason": "numeric_inconsistency" if isinstance(err, NumericInconsistency) else "invalid_explanation",
                    "detail": str(err), "rejected_route": res.route, "rejected_model": res.model,
                    "numbers": getattr(err, "numbers", [])}
        res = offline_explain(SYSTEM, messages, SCHEMA, None)
        res.route = "offline"
        data = res.data
        hyps = _validate(data, evidence, labelled)
    used = sorted({r for h in hyps for r in h["citations"]}, key=lambda s: int(s[1:]))
    citations = [{"label": lbl, "txn_id": str(labelled[lbl].id), "document_id": str(labelled[lbl].document_id),
                  "page_no": labelled[lbl].page_no, "bbox": labelled[lbl].bbox, "snippet": labelled[lbl].description}
                 for lbl in used]
    return {
        "text": data.get("summary", ""), "hypotheses": hyps, "next_evidence": list(data.get("next_evidence", [])),
        "citations": citations, "draft": True, "status": "draft", "label": "AI draft - reviewer approval required",
        "numeric_check": "passed", "evidence_hash": hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest(),
        "model": res.model, "route": res.route, "generated_at": datetime.now(timezone.utc).isoformat(),
        "generated_by": str(actor_id), "fallback": fallback,
    }


# ---------------------------------------------------------------- offline (rule-based narration)

_RULES = {
    "amount_mismatch": [
        ("Bank charges, TDS or a discount may have been deducted from the payment, leaving a difference of {diff}.",
         "high", ["Bank advice / charges statement for the date", "Form 16A or TDS certificate from the payer"]),
        ("The books may record the invoice value while the bank shows a part-payment.", "medium",
         ["Customer/vendor ledger confirmation", "Remittance advice"]),
    ],
    "missing_in_books": [
        ("The bank entry of {amount} may not yet be recorded in the books (unrecorded receipt, charge or interest).",
         "high", ["Voucher or invoice supporting the bank entry", "Bank statement narration details"]),
        ("It may be recorded under a different date or a combined entry.", "low", ["Day book for nearby dates"]),
    ],
    "missing_in_source": [
        ("The book entry of {amount} may be a cheque issued but not yet presented (timing difference).", "high",
         ["Next month's bank statement", "Cheque register"]),
        ("The entry may have been posted to the wrong bank account.", "low", ["Other bank account statements"]),
    ],
    "ambiguous_match": [
        ("Several rows carry the same amount, so the engine could not choose a unique match.", "high",
         ["Reference numbers or invoice numbers for each candidate", "Party confirmation"]),
    ],
    "duplicate": [
        ("The same transaction may have been recorded twice.", "high", ["Original voucher", "Revised statement"]),
    ],
}
_DEFAULT_RULE = [("The difference needs a reviewer's judgement; the evidence rows are listed for review.", "medium",
                  ["Supporting voucher for each evidence row"])]


def offline_explain(system, messages, schema, documents) -> AIResult:
    ev = evidence_from_messages(messages)
    ex = ev.get("exception", {})
    labels = [e["label"] for e in ev.get("evidence", [])]
    fill = {"amount": ex.get("amount", ""), "diff": ex.get("difference", ex.get("amount", ""))}
    hyps, nxt = [], []
    for text_, lik, docs in _RULES.get(ex.get("kind"), _DEFAULT_RULE):
        hyps.append({"hypothesis": text_.format(**fill), "evidence": labels, "likelihood": lik})
        nxt += [d for d in docs if d not in nxt]
    summary = f"{ex.get('kind', 'exception').replace('_', ' ').capitalize()} of {ex.get('amount', '')} " \
              f"based on evidence {', '.join(labels)}."
    data = {"summary": summary, "hypotheses": hyps, "next_evidence": nxt}
    return AIResult(text=json.dumps(data), data=data, model="offline-rules")


gateway.register_offline("explain", offline_explain)
