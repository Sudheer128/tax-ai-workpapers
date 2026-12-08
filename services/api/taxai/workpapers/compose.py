"""Natural-language workpaper builder (F-038).

The LLM (gateway task "compose_template") only drafts template DSL: structure, labels, filters and
formulas over references. It never sees or produces amounts. The draft is always labelled
"AI draft" and must pass the validator (fields exist, formulas compile, sources resolve) before it
can be saved (marketplace.submit) or exported (service.generate re-validates).
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from taxai import audit
from taxai.ai import gateway
from taxai.workpapers import dsl, engine, inputs

TASK = "compose_template"

DSL_SCHEMA = {
    "type": "object",
    "required": ["code", "version", "name", "sheets"],
    "properties": {
        "code": {"type": "string"}, "version": {"type": "string"}, "name": {"type": "string"},
        "description": {"type": "string"}, "engagement_types": {"type": "array", "items": {"type": "string"}},
        "lookups": {"type": "object"},
        "sheets": {"type": "array", "items": {"type": "object", "required": ["name", "blocks"],
                                              "properties": {"name": {"type": "string"}, "title": {"type": "string"},
                                                             "blocks": {"type": "array", "items": {"type": "object"}}}}},
    },
}


def system_prompt() -> str:
    return (
        "You design tax workpaper templates for Indian CA firms in a declarative JSON DSL. Output ONLY one JSON "
        "object matching the schema; no prose. Never include any amount, client name or identifier: the engine "
        "fills values from documents.\n"
        "Blocks: summary {type,id,title,rows:[{id,label,formula,note?}]}, tieout (summary + difference, "
        "tolerance_paise), schedule {type,id,title,source:'transactions'|'fields',filter,columns:[{key,header,field,"
        "money?,total?,lookup?}],sort?}, exceptions {type,id,title,filter:{recon_kind,status,severity}}, "
        "sources {type,id,title}, notes {type,id,title}.\n"
        f"Transaction attributes: {', '.join(sorted(dsl.TXN_FIELDS))}, extra.<name>_paise. "
        f"Field attributes: {', '.join(sorted(dsl.FIELD_FIELDS))}.\n"
        f"source_kind values: {', '.join(sorted(dsl.SOURCE_KINDS))}. doc_type values: {', '.join(sorted(dsl.DOC_TYPES))}. "
        f"recon_kind values: {', '.join(sorted(dsl.RECON_KINDS))}.\n"
        f"Known field keys: {', '.join(sorted(dsl.FIELD_KEYS))}.\n"
        "Formulas reference {row_id} or {schedule_id.total.column_key} and may use + - SUM ABS MIN MAX and integer "
        "multipliers only."
    )


# ---------------------------------------------------------------- offline (keyword-based drafting)

# keyword -> (source_kind, sheet label, extra columns). Order matters: first match wins per source.
_SOURCES = [
    (("bank statement", "bank"), "bank", "Bank", []),
    (("ledger", "books", "book "), "ledger", "Books", [{"key": "account", "header": "Account", "field": "account_code"}]),
    (("26as", "26 as", "form 168", "tds"), "26as", "26AS", [{"key": "section", "header": "Section", "field": "section"},
                                                           {"key": "tds", "header": "TDS (₹)", "field": "tax_paise",
                                                            "money": True, "total": True}]),
    (("ais",), "ais", "AIS", [{"key": "section", "header": "Section", "field": "section"}]),
    (("tis",), "tis", "TIS", []),
    (("form 16", "form16", "salary"), "form16", "Form 16", [{"key": "tds", "header": "TDS (₹)", "field": "tax_paise",
                                                            "money": True, "total": True}]),
    (("2b", "gstr"), "gstr2b", "GSTR-2B", [{"key": "gstin", "header": "Supplier GSTIN", "field": "tax_id"}]),
    (("purchase",), "purchase", "Purchases", [{"key": "gstin", "header": "Supplier GSTIN", "field": "tax_id"}]),
    (("sales",), "sales", "Sales", []),
    (("invoice",), "invoice", "Invoices", []),
]
# pairs that have a reconciliation: (left, right, recon_kind)
_PAIRS = [("bank", "ledger", "bank_vs_books"), ("ais", "ledger", "ais_vs_books"), ("26as", "ledger", "26as_vs_books"),
          ("form16", "26as", "form16_vs_26as"), ("gstr2b", "purchase", "gstr2b_vs_books")]


def _slug(text: str) -> str:
    words = [w for w in "".join(ch if ch.isalnum() else " " for ch in text.lower()).split() if w.isascii()][:5]
    code = "_".join(words) or "custom"
    return ("nl_" + code)[:50]


def offline_compose(system, messages, schema, documents) -> gateway.AIResult:
    """Deterministic stand-in for the LLM: builds schedules, a tie-out and exceptions from keywords in the request.
    It never emits amounts; the result still goes through the same validator as an LLM draft."""
    text = " ".join(m["content"] for m in messages if isinstance(m.get("content"), str))
    low = f" {text.lower()} "
    kinds = []
    for words, kind, label, extra in _SOURCES:
        if any(w in low for w in words) and kind not in [k for k, *_ in kinds]:
            kinds.append((kind, label, extra))
    if not kinds:
        kinds = [("bank", "Bank", []), ("ledger", "Books", [])]
    sheets, sched_ids = [], {}
    for kind, label, extra in kinds:
        sid = f"{kind if kind[0].isalpha() else 'f' + kind}_txns"
        sched_ids[kind] = sid
        cols = [{"key": "date", "header": "Date", "field": "txn_date"},
                {"key": "description", "header": "Description", "field": "description"},
                {"key": "reference", "header": "Reference", "field": "reference"}, *extra,
                {"key": "amount", "header": "Amount (₹)", "field": "amount_paise", "money": True, "total": True},
                {"key": "page", "header": "Page", "field": "page_no"}]
        sheets.append({"name": label, "title": f"{label} lines", "blocks": [
            {"type": "schedule", "id": sid, "title": f"{label} lines", "source": "transactions",
             "filter": {"source_kind": [kind]}, "columns": cols}]})
    present = set(sched_ids)
    tie_blocks = []
    for left, right, recon in _PAIRS:
        if left in present and right in present:
            tid = f"{recon}_tie".replace("26as", "as26")
            lid, rid = f"{tid}_l", f"{tid}_r"
            tie_blocks += [
                {"type": "tieout", "id": tid, "title": f"{recon.replace('_', ' ')} tie-out", "difference": f"{tid}_diff",
                 "tolerance_paise": 0, "rows": [
                     {"id": lid, "label": f"Total per {left}", "formula": f"{{{sched_ids[left]}.total.amount}}"},
                     {"id": rid, "label": f"Total per {right}", "formula": f"{{{sched_ids[right]}.total.amount}}"},
                     {"id": f"{tid}_diff", "label": "Difference", "formula": f"{{{lid}}} - {{{rid}}}",
                      "note": "Explained by the exceptions below"}]},
                {"type": "exceptions", "id": f"{tid}_exc", "title": "Reconciling items",
                 "filter": {"recon_kind": [recon]}}]
    if not tie_blocks:
        tie_blocks = [{"type": "summary", "id": "summary", "title": "Summary", "rows": [
            {"id": f"total_{sched_ids[k]}", "label": f"Total {k}", "formula": f"{{{sched_ids[k]}.total.amount}}"}
            for k in sched_ids]}]
    name = text.strip().splitlines()[0][:120] or "Custom workpaper"
    draft = {"code": _slug(name), "version": "0.1.0", "name": name,
             "description": "Drafted offline from keywords in the request; review before saving.",
             "engagement_types": ["income_tax", "gst", "tds", "audit"],
             "sheets": [{"name": "Summary", "title": name, "blocks": tie_blocks}, *sheets,
                        {"name": "Documents", "blocks": [{"type": "sources", "id": "docs", "title": "Documents relied on"}]}]}
    return gateway.AIResult(text=json.dumps(draft), data=draft, model="offline-keywords")


gateway.register_offline(TASK, offline_compose)


def _parse(res) -> dict | None:
    if isinstance(res.data, dict):
        return res.data
    try:
        v = json.loads(res.text)
        return v if isinstance(v, dict) else None
    except (TypeError, ValueError):
        return None


def _checked(res, known_keys) -> tuple[dict | None, dict]:
    draft = _parse(res)
    if draft is None:
        return None, {"ok": False, "checks": {"schema": False}, "errors": [
            {"check": "schema", "path": "$", "message": "the AI response was not a JSON template"}], "warnings": []}
    return draft, dsl.validate(draft, known_field_keys=known_keys)


def compose(db: Session, firm_id, actor_id, description: str, engagement=None, known_keys: set[str] | None = None) -> dict:
    redacted, _ = gateway.redact(description)
    messages = [{"role": "user", "content": redacted}]
    res = gateway.complete(firm_id, TASK, system=system_prompt(), messages=messages, schema=DSL_SCHEMA, db=db)
    draft, report = _checked(res, known_keys)
    fallback = None
    if not report["ok"] and res.route not in ("", "offline"):
        # An external model's draft that fails validation is replaced by the keyword draft when that one is valid.
        alt = offline_compose(None, messages, DSL_SCHEMA, None)
        alt.route = "offline"
        alt_draft, alt_report = _checked(alt, known_keys)
        if alt_report["ok"]:
            fallback = {"reason": "invalid_draft", "rejected_route": res.route, "rejected_model": res.model,
                        "errors": report["errors"][:10]}
            res, draft, report = alt, alt_draft, alt_report
    preview = None
    if report["ok"] and engagement is not None:
        model = engine.build(draft, inputs.load(db, engagement))
        preview = {"totals": {c.name: c.expected for sh in model.sheets for row in sh.rows for c in row
                              if c.kind == "formula" and c.name and "#" not in c.name},
                   "sheets": [{"name": sh.name, "rows": sum(1 for r in sh.rows if r)} for sh in model.sheets],
                   "linked_figures": sum(1 for sh in model.sheets for row in sh.rows for c in row if c.ref)}
    audit.record(db, firm_id, actor_id, "template.composed", "template", draft.get("code") if draft else None,
                 after={"valid": report["ok"], "route": res.route, "model": res.model})
    return {"draft": draft, "validation": report, "ai_draft": True, "label": "AI draft", "preview": preview,
            "model": res.model, "route": res.route, "fallback": fallback,
            "next_step": "Review the draft, then save it with POST /marketplace/templates" if report["ok"]
            else "Fix the validation errors before this template can be saved or exported"}
