"""Versioned missing-document checklist templates by engagement type, financial year and tax law (F-007, F-062).

Item `code` is the canonical `documents.doc_type` that satisfies the item, so a processed
document of that type marks the item received automatically.

Templates are rules, not advice. They need CA / tax SME sign-off before production (R-01);
see docs/open-items/platform.md. Bump TEMPLATE_VERSION whenever any item changes.
"""
import re

TEMPLATE_VERSION = "2026.1"

FY_RE = re.compile(r"^(\d{4})-(\d{2})$")

# Engagement-type aliases accepted from the API / public tool.
ALIASES = {
    "income_tax": "income_tax_salaried",
    "income_tax_individual": "income_tax_salaried",
    "itr": "income_tax_salaried",
    "salaried": "income_tax_salaried",
    "income_tax_salaried": "income_tax_salaried",
    "business": "income_tax_business",
    "income_tax_business": "income_tax_business",
    "gst": "gst",
    "tds": "tds",
    "audit": "audit",
}

BUSINESS_CLIENT_TYPES = {"business", "proprietor", "firm", "partnership", "llp", "company", "huf_business"}


def _it_labels(tax_law: str) -> dict[str, str]:
    """Form names differ under the Income-tax Act 2025 (tax year 2026-27 onwards). SME to confirm numbering."""
    if tax_law == "ITA2025":
        return {
            "form16": "Form 130 (salary TDS certificate; formerly Form 16) from each employer",
            "form26as": "Form 168 annual tax statement (formerly Form 26AS)",
            "ais": "Annual Information Statement (AIS) for the tax year",
            "tis": "Taxpayer Information Summary (TIS) for the tax year",
        }
    return {
        "form16": "Form 16 (Part A and B) from each employer",
        "form26as": "Form 26AS tax credit statement",
        "ais": "Annual Information Statement (AIS)",
        "tis": "Taxpayer Information Summary (TIS)",
    }


def _items(kind: str, tax_law: str) -> list[dict]:
    it = _it_labels(tax_law)
    period = "tax year" if tax_law == "ITA2025" else "financial year"
    bank = {"code": "bank_statement", "label": f"Bank statements for every account, full {period}", "required": True}
    if kind == "income_tax_salaried":
        return [
            {"code": "form16", "label": it["form16"], "required": True},
            {"code": "form26as", "label": it["form26as"], "required": True},
            {"code": "ais", "label": it["ais"], "required": True},
            {"code": "tis", "label": it["tis"], "required": False},
            bank,
            {"code": "salary_slip", "label": "Salary slips (to support HRA / allowance breakup)", "required": False},
            {"code": "investment_proof", "label": "Deduction proofs (80C, 80D etc.; old regime only)", "required": False},
            {"code": "rent_receipt", "label": "Rent receipts / rent agreement (HRA claim)", "required": False},
            {"code": "capital_gains", "label": "Capital gains statements (broker / mutual fund)", "required": False},
        ]
    if kind == "income_tax_business":
        return [
            {"code": "form26as", "label": it["form26as"], "required": True},
            {"code": "ais", "label": it["ais"], "required": True},
            {"code": "tis", "label": it["tis"], "required": False},
            bank,
            {"code": "ledger", "label": "Books of account / general ledger export (Tally or other)", "required": True},
            {"code": "sales_register", "label": "Sales register", "required": True},
            {"code": "purchase_register", "label": "Purchase register", "required": True},
            {"code": "invoice", "label": "Material invoices (large or unusual items)", "required": False},
            {"code": "capital_gains", "label": "Capital gains statements", "required": False},
            {"code": "investment_proof", "label": "Deduction proofs (old regime only)", "required": False},
        ]
    if kind == "gst":
        return [
            {"code": "gstr2b", "label": "GSTR-2B statements for each month / quarter", "required": True},
            {"code": "purchase_register", "label": "Purchase register (for input tax credit matching)", "required": True},
            {"code": "sales_register", "label": "Sales register (outward supplies)", "required": True},
            {"code": "invoice", "label": "Purchase invoices for unmatched input tax credit", "required": False},
            {"code": "ledger", "label": "GST ledgers from books", "required": False},
            {"code": "bank_statement", "label": "Bank statements (payment verification)", "required": False},
        ]
    if kind == "tds":
        return [
            {"code": "ledger", "label": "Expense ledgers subject to TDS (rent, contractors, professional fees)", "required": True},
            {"code": "form26as", "label": it["form26as"] + " (deductor-side credits)", "required": True},
            bank,
            {"code": "invoice", "label": "Vendor invoices for TDS-applicable payments", "required": False},
        ]
    if kind == "audit":
        return [
            {"code": "ledger", "label": "Trial balance and general ledger", "required": True},
            bank,
            {"code": "sales_register", "label": "Sales register", "required": True},
            {"code": "purchase_register", "label": "Purchase register", "required": True},
            {"code": "form26as", "label": it["form26as"], "required": True},
            {"code": "ais", "label": it["ais"], "required": False},
            {"code": "gstr2b", "label": "GSTR-2B (if GST registered)", "required": False},
        ]
    raise ValueError(f"unknown engagement type '{kind}'")


def resolve_kind(engagement_type: str, client_type: str | None = None) -> str:
    kind = ALIASES.get((engagement_type or "").strip().lower())
    if kind is None:
        raise ValueError(f"unknown engagement type '{engagement_type}'")
    if kind == "income_tax_salaried" and (client_type or "").lower() in BUSINESS_CLIENT_TYPES:
        kind = "income_tax_business"
    return kind


def tax_law_for_fy(fy: str) -> str:
    m = FY_RE.match(fy or "")
    if not m or (int(m.group(1)) + 1) % 100 != int(m.group(2)):
        raise ValueError("financial_year must look like 2025-26")
    return "ITA2025" if int(m.group(1)) >= 2026 else "ITA1961"


def template_code(kind: str, financial_year: str, tax_law: str) -> str:
    return f"IN-CHK-{kind.upper().replace('_', '-')}-{tax_law}-FY{financial_year}"


def for_engagement(engagement_type: str, financial_year: str, tax_law: str | None = None,
                   client_type: str | None = None) -> list[dict]:
    """Checklist items `[{code, label, required, template_code, template_version}]` (contract interface)."""
    law = tax_law or tax_law_for_fy(financial_year)
    if law != tax_law_for_fy(financial_year):
        raise ValueError(f"tax law {law} does not apply to {financial_year}")
    kind = resolve_kind(engagement_type, client_type)
    code = template_code(kind, financial_year, law)
    return [{**i, "template_code": code, "template_version": TEMPLATE_VERSION} for i in _items(kind, law)]


def describe(engagement_type: str, financial_year: str, client_type: str | None = None) -> dict:
    law = tax_law_for_fy(financial_year)
    kind = resolve_kind(engagement_type, client_type)
    items = for_engagement(kind, financial_year, law)
    return {"engagement_type": kind, "financial_year": financial_year, "tax_law": law,
            "period_label": "tax year" if law == "ITA2025" else "financial year",
            "template_code": items[0]["template_code"], "template_version": TEMPLATE_VERSION,
            "items": [{"code": i["code"], "label": i["label"], "required": i["required"]} for i in items]}


SUPPORTED_TYPES = ["income_tax_salaried", "income_tax_business", "gst", "tds", "audit"]
