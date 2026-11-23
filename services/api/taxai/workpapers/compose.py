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


def _parse(res) -> dict | None:
    if isinstance(res.data, dict):
        return res.data
    try:
        v = json.loads(res.text)
        return v if isinstance(v, dict) else None
    except (TypeError, ValueError):
        return None


def compose(db: Session, firm_id, actor_id, description: str, engagement=None, known_keys: set[str] | None = None) -> dict:
    redacted, _ = gateway.redact(description)
    res = gateway.complete(firm_id, TASK, system=system_prompt(),
                           messages=[{"role": "user", "content": redacted}], schema=DSL_SCHEMA, db=db)
    draft = _parse(res)
    if draft is None:
        report = {"ok": False, "checks": {"schema": False}, "errors": [
            {"check": "schema", "path": "$", "message": "the AI response was not a JSON template"}], "warnings": []}
    else:
        report = dsl.validate(draft, known_field_keys=known_keys)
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
            "model": res.model, "route": res.route,
            "next_step": "Review the draft, then save it with POST /marketplace/templates" if report["ok"]
            else "Fix the validation errors before this template can be saved or exported"}
