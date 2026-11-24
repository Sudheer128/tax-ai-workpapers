"""F-037: tax planning scenarios. taxcalc computes; the LLM only explains the computed figures.

Figures come from reviewer-verified extracted fields (confirmed/corrected) where available and
from explicit user assumptions otherwise; every figure carries its source. The explanation is
checked so it can only quote numbers that the deterministic computation produced; otherwise a
rule-based explanation is used.
"""
import json

from sqlalchemy import select
from sqlalchemy.orm import aliased

from taxai.ai import gateway, grounding
from taxai.ai.gateway import AIResult, AIUnavailable
from taxai.copilot.common import evidence_from_messages, evidence_message
from taxai.models import Document, ExtractedField
from taxai.taxcalc.engine import INCOME_KEYS, compute

DISCLAIMER = "What-if scenario for planning discussion only. Not filing advice. Rates are a draft pending SME approval."

# Verified field keys (set by the parsers module) that map onto calculator inputs.
# Verified extracted-field key -> calculator head. Keys follow the canonical parser keys (DOCAI-A,
# docs/open-items/parsers.md): Form 16 `gross_salary` is the salary head (the calculator applies the
# standard deduction itself, so `income_chargeable_salaries` is deliberately not mapped: it would
# deduct twice). The other keys are accepted aliases for values a reviewer enters or a future parser emits.
FIELD_MAP = {
    "gross_salary": ("income", "salary"), "salary_gross": ("income", "salary"), "total_salary": ("income", "salary"),
    "income_from_salary": ("income", "salary"),
    "interest_income": ("income", "other_sources"), "other_income": ("income", "other_sources"),
    "income_other_sources": ("income", "other_sources"),
    "business_income": ("income", "business"), "house_property_income": ("income", "house_property"),
    "deduction_80c": ("deductions", "80C"), "deduction_80ccd1b": ("deductions", "80CCD1B"),
    "deduction_80d": ("deductions", "80D_self"), "deduction_80tta": ("deductions", "80TTA"),
}

SYSTEM = (
    "Explain an old-vs-new regime income-tax comparison to a chartered accountant. The figures were computed by a "
    "deterministic calculator; quote them exactly and never compute, round or estimate any new figure. Mention the "
    "main drivers of the difference and that this is not filing advice."
)
SCHEMA = {"type": "object", "properties": {"explanation": {"type": "string"}}, "required": ["explanation"]}


_Newer = aliased(Document)


def verified_figures(db, engagement_id) -> dict[str, dict]:
    out: dict[str, dict] = {}
    rows = db.execute(select(ExtractedField, Document).join(Document, Document.id == ExtractedField.document_id)
                      .where(Document.engagement_id == engagement_id,
                             Document.status.notin_(("rejected", "duplicate", "failed")),
                             # a document replaced by a newer version (F-013) must not add its figures again
                             ~select(_Newer.id).where(_Newer.version_of == Document.id).exists(),
                             ExtractedField.status.in_(("confirmed", "corrected")),
                             ExtractedField.data_type == "money", ExtractedField.value_paise.is_not(None))
                      .order_by(Document.created_at)).all()
    for f, d in rows:
        m = FIELD_MAP.get(f.field_key)
        if m is None:
            continue
        key = f"{m[0]}.{m[1]}"
        src = {"field_id": str(f.id), "document_id": str(d.id), "page_no": f.page_no, "field_key": f.field_key}
        if key in out:  # same head from several documents: add, keeping every source
            out[key]["value_paise"] += f.value_paise
            out[key]["sources"].append(src)
        else:
            out[key] = {"value_paise": f.value_paise, "source": "verified_field", "sources": [src]}
    return out


def _deterministic_explanation(results: dict, lower: str | None, diff: int) -> str:
    o, n = results["old"], results["new"]
    s = (f"Old regime tax: {grounding.rupees(o['total_tax_paise'])} on taxable income "
         f"{grounding.rupees(o['taxable_income_paise'])}. New regime tax: {grounding.rupees(n['total_tax_paise'])} on "
         f"taxable income {grounding.rupees(n['taxable_income_paise'])}.")
    if lower:
        s += f" The {lower} regime is lower by {grounding.rupees(diff)} under these assumptions."
    else:
        s += " Both regimes give the same tax under these assumptions."
    return s + " This is a what-if comparison, not filing advice."


def run(db, firm_id, engagement, assumptions: dict) -> dict:
    tax_year = assumptions.get("tax_year") or engagement.financial_year
    figures = verified_figures(db, engagement.id)
    inputs: dict[str, dict] = {"income": {}, "deductions": {}}
    provenance = []
    for key, v in figures.items():
        group, name = key.split(".")
        inputs[group][name] = v["value_paise"]
    for group in ("income", "deductions"):
        for name, val in (assumptions.get(group) or {}).items():
            val = int(val)
            overridden = f"{group}.{name}" in figures
            inputs[group][name] = val
            figures[f"{group}.{name}"] = {"value_paise": val, "source": "assumption", "sources": [],
                                          "overrides_verified": overridden}
    for key, v in sorted(figures.items()):
        provenance.append({"input": key, "value_paise": v["value_paise"], "source": v["source"],
                           "sources": v["sources"], "overrides_verified": v.get("overrides_verified", False)})
    if not any(inputs["income"].get(k) for k in INCOME_KEYS):
        raise ValueError("no verified income figures and no income assumptions given")
    kw = {"age_category": assumptions.get("age_category", "below_60"), "resident": assumptions.get("resident", True)}
    results = {reg: compute(tax_year, reg, inputs["income"], inputs["deductions"], **kw).to_dict()
               for reg in ("old", "new")}
    o, n = results["old"]["total_tax_paise"], results["new"]["total_tax_paise"]
    lower = None if o == n else ("old" if o < n else "new")
    diff = abs(o - n)
    explanation, source, route = _deterministic_explanation(results, lower, diff), "rule", None
    facts = {"tax_year": tax_year, "lower_regime": lower, "difference": grounding.rupees(diff),
             "old": _facts(results["old"]), "new": _facts(results["new"])}
    try:
        res = gateway.complete(firm_id, "scenario_explain", system=SYSTEM, schema=SCHEMA, db=db,
                               messages=evidence_message("Explain this comparison.", facts))
        text_ = ((res.data or {}).get("explanation") or "").strip()
        allowed = grounding.number_set(json.dumps(facts, ensure_ascii=False))
        if text_ and not grounding.unsupported_numbers(text_, allowed):
            explanation, source = text_, "ai"
        route = res.route
    except AIUnavailable:
        pass
    return {
        "tax_year": tax_year, "results": results, "lower_regime": lower, "difference_paise": diff,
        "inputs": provenance, "assumptions": results["old"]["assumptions"] + [
            f"{p['input']} = {grounding.rupees(p['value_paise'])} from "
            + ("user assumption" + (" (overrides a verified figure)" if p["overrides_verified"] else "")
               if p["source"] == "assumption" else "reviewer-verified document fields")
            for p in provenance],
        "formulas": {"old": results["old"]["steps"], "new": results["new"]["steps"]},
        "limitations": results["old"]["limitations"],
        "rates": {"code": results["old"]["rates_code"], "version": results["old"]["rates_version"],
                  "status": results["old"]["rates_status"]},
        "explanation": {"text": explanation, "source": source, "route": route, "draft": True},
        "disclaimer": DISCLAIMER, "not_filing_advice": True, "draft": True,
    }


def _facts(r: dict) -> dict:
    return {k.replace("_paise", ""): grounding.rupees(v) for k, v in r.items()
            if k.endswith("_paise") and isinstance(v, int)} | {"steps": r["steps"]}


def offline_scenario(system, messages, schema, documents) -> AIResult:
    f = evidence_from_messages(messages)
    o, n = f.get("old", {}), f.get("new", {})
    text_ = (f"Under the old regime the tax payable is {o.get('total_tax')} on total income {o.get('taxable_income')}, "
             f"and under the new regime it is {n.get('total_tax')} on total income {n.get('taxable_income')}. ")
    if f.get("lower_regime"):
        text_ += f"The {f['lower_regime']} regime is lower by {f.get('difference')} on these figures. "
    text_ += "Deductions such as 80C are only available under the old regime. This is not filing advice."
    data = {"explanation": text_}
    return AIResult(text=json.dumps(data), data=data, model="offline-rules")


gateway.register_offline("scenario_explain", offline_scenario)
