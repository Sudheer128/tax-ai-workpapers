"""Field catalogue per document type + deterministic value parsing (money, dates, ids).

Critical fields are the ones a reviewer must see before they can feed a workpaper: totals,
balances, tax deducted and the identifiers that tie a document to the taxpayer. Stage 62 asks the
LLM only for critical fields that stage 60 (deterministic parsers) did not produce.

Money is parsed here from document text with `Decimal` into integer paise. LLM output is never
trusted for amounts: the amount is re-read from the located source words.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class FieldSpec:
    key: str
    data_type: str  # money | date | text | id
    critical: bool
    labels: tuple[str, ...] = field(default_factory=tuple)
    pattern: str | None = None  # regex an `id` value must match (after normalisation)


PAN_RE = r"[A-Z]{5}[0-9]{4}[A-Z]"
TAN_RE = r"[A-Z]{4}[0-9]{5}[A-Z]"
GSTIN_RE = r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]"

S = FieldSpec
# Keys follow the canonical parser keys (docs/open-items/parsers.md, `taxai.parsers.registry`) wherever both
# describe the same value, so stage 62 can recover a canonical critical field the parser missed and stage 75
# routes it under the same name. Criticality of a key the parser publishes is the parser's (see
# `critical_keys`); the flags below mirror it. Keys only this catalogue knows (e.g. `itc_available`,
# investment proofs) keep their own flag.
FIELD_SPECS: dict[str, list[FieldSpec]] = {
    "bank_statement": [
        S("account_masked", "id", True, ("Account Number", "Account No.", "Account No", "A/c No.", "A/c No",
                                          "खाता संख्या", "खाते क्रमांक", "கணக்கு எண்", "ખાતા નંબર"), r"[0-9X*]{6,20}"),
        S("opening_balance", "money", True, ("Opening Balance", "Balance B/F", "Opening Bal", "प्रारंभिक शेष",
                                             "सुरुवातीची शिल्लक", "தொடக்க இருப்பு", "શરૂઆતની બાકી")),
        S("closing_balance", "money", True, ("Closing Balance", "Balance C/F", "Closing Bal", "अंतिम शेष",
                                             "अखेरची शिल्लक", "இறுதி இருப்பு", "અંતિમ બાકી")),
        S("ifsc", "id", False, ("IFSC Code", "IFSC"), r"[A-Z]{4}0[A-Z0-9]{6}"),
        S("account_holder", "text", False, ("Account Holder", "Customer Name")),
    ],
    "form16": [
        S("employer_tan", "id", True, ("TAN of the Deductor", "TAN of Employer", "TAN of Deductor"), TAN_RE),
        S("employee_pan", "id", True, ("PAN of the Employee", "PAN of Employee", "Employee PAN"), PAN_RE),
        S("gross_salary", "money", True, ("Gross Salary", "Gross Total Salary")),
        S("tds_total", "money", True, ("Total Tax Deducted", "Tax Deducted at Source", "TDS Deducted")),
        S("total_taxable_income", "money", False, ("Total Taxable Income", "Taxable Income")),
        S("assessment_year", "text", True, ("Assessment Year",)),
    ],
    "invoice": [
        S("invoice_number", "id", True, ("Invoice No.", "Invoice No", "Invoice Number", "Bill No."), r"[A-Z0-9/\-]{1,30}"),
        S("invoice_date", "date", True, ("Invoice Date", "Date of Invoice", "Bill Date")),
        S("supplier_gstin", "id", True, ("Supplier GSTIN", "GSTIN/UIN", "GSTIN"), GSTIN_RE),
        S("taxable_value", "money", True, ("Taxable Value", "Sub Total", "Subtotal")),
        S("tax_amount", "money", False, ("Total Tax", "GST Amount", "Tax Amount")),
        S("total_amount", "money", True, ("Grand Total", "Invoice Total", "Total Amount", "Amount Payable")),
    ],
    "salary_slip": [
        S("gross_earnings", "money", True, ("Gross Earnings", "Total Earnings", "Gross Pay")),
        S("total_deductions", "money", False, ("Total Deductions",)),
        S("net_pay", "money", True, ("Net Pay", "Net Salary", "Take Home")),
        S("pay_period", "text", True, ("Pay Period", "Salary for the month of")),
    ],
    "rent_receipt": [
        S("rent_amount", "money", True, ("Rent Amount", "Rent of", "Sum of")),
        S("landlord_pan", "id", False, ("PAN of Landlord", "Landlord PAN"), PAN_RE),
        S("landlord_name", "text", False, ("Landlord Name", "Received from")),
        S("rent_period", "text", False, ("For the month of", "Rent Period")),
    ],
    "form26as": [
        S("pan", "id", True, ("Permanent Account Number (PAN)", "PAN"), PAN_RE),
        S("financial_year", "text", True, ("Financial Year",)),
        S("total_tds", "money", False, ("Total Tax Deducted", "Total TDS", "Total Amount of Tax Deducted")),
        S("assessment_year", "text", False, ("Assessment Year",)),
    ],
    "ais": [
        S("pan", "id", True, ("PAN",), PAN_RE),
        S("financial_year", "text", True, ("Financial Year",)),
        S("total_tds", "money", False, ("Total TDS", "TDS/TCS Total")),
    ],
    "tis": [
        S("pan", "id", True, ("PAN",), PAN_RE),
        S("financial_year", "text", True, ("Financial Year",)),
    ],
    "gstr2b": [
        S("gstin", "id", True, ("GSTIN",), GSTIN_RE),
        S("return_period", "text", True, ("Return Period", "Tax Period")),
        S("itc_available", "money", True, ("Total ITC Available", "Net ITC Available", "ITC Available")),
    ],
    "capital_gains": [
        S("ltcg_total", "money", True, ("Total Long Term Capital Gain", "Long Term Capital Gain", "Total LTCG", "LTCG")),
        S("stcg_total", "money", True, ("Total Short Term Capital Gain", "Short Term Capital Gain", "Total STCG", "STCG")),
    ],
    "investment_proof": [
        S("amount", "money", True, ("Premium Amount", "Amount Paid", "Contribution Amount", "Total Premium")),
        S("policy_number", "id", False, ("Policy Number", "Policy No.", "Policy No"), r"[A-Z0-9\-/]{4,30}"),
        S("section", "text", False, ("Eligible under Section", "Section")),
    ],
    "ledger": [
        S("opening_balance", "money", True, ("Opening Balance",)),
        S("closing_balance", "money", True, ("Closing Balance",)),
    ],
    "purchase_register": [S("total_taxable_value", "money", True, ("Total Taxable Value", "Total"))],
    "sales_register": [S("total_taxable_value", "money", True, ("Total Taxable Value", "Total"))],
}
del S


# Generic label / value captures (`taxai.parsers.generic`): `other.<slug of label>`, never critical, never
# reviewed, and left out of everything that totals, scores or exports typed fields.
OTHER_PREFIX = "other."


def is_other(key: str | None) -> bool:
    return bool(key) and key.startswith(OTHER_PREFIX)


def specs_for(doc_type: str | None) -> list[FieldSpec]:
    return FIELD_SPECS.get(doc_type or "", [])


def spec(doc_type: str | None, key: str) -> FieldSpec | None:
    return next((s for s in specs_for(doc_type) if s.key == key), None)


def _parser_expected(doc_type: str | None) -> dict[str, bool]:
    try:
        import importlib
        reg = importlib.import_module("taxai.parsers.registry")
        return reg.expected_fields(doc_type) if doc_type else {}
    except Exception:  # parsers not installed: our catalogue is authoritative
        return {}


def critical_keys(doc_type: str | None) -> list[str]:
    """Critical keys for a type. When a deterministic parser exists for the type, its published
    field list is authoritative (canonical keys and their criticality). Critical keys of our catalogue
    that the parser does not publish at all (a value only this catalogue knows, e.g. GSTR-2B
    `itc_available`) stay critical too, so nothing that used to need a reviewer silently stops needing one."""
    expected = _parser_expected(doc_type)
    keys = [k for k, critical in expected.items() if critical]
    return keys + [s.key for s in specs_for(doc_type) if s.critical and s.key not in expected and s.key not in keys]


def is_critical(doc_type: str | None, key: str) -> bool:
    """Same rule as `critical_keys` for a single key (used by stage 75 routing)."""
    expected = _parser_expected(doc_type)
    if key in expected:
        return expected[key]
    sp = spec(doc_type, key)
    return bool(sp and sp.critical)


# ---------------------------------------------------------------- normalisation & parsing

_DIGIT_MAP = {}
for _base in (0x0966, 0x09E6, 0x0A66, 0x0AE6, 0x0B66, 0x0BE6, 0x0C66, 0x0CE6, 0x0D66):  # Indic digit blocks
    for _i in range(10):
        _DIGIT_MAP[_base + _i] = str(_i)


def ascii_digits(s: str) -> str:
    return s.translate(_DIGIT_MAP)


def norm_text(s: str | None) -> str:
    """Case/space/punctuation-insensitive form used to compare text values and quotes."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", ascii_digits(s)).upper()
    return "".join(ch for ch in s if ch.isalnum() or unicodedata.category(ch).startswith("M"))


def norm_token(s: str) -> str:
    return norm_text(s)


_CURRENCY = re.compile(r"(?i)^(?:₹|rs\.?|inr|र\.|रु\.?)\s*")
_MONEY_BODY = re.compile(r"^-?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d{1,2})?$")


def parse_money(raw: str | None) -> int | None:
    """'₹ 1,23,456.78' -> 12345678 paise. Returns None if the text is not unambiguously an amount."""
    if raw is None:
        return None
    s = ascii_digits(str(raw)).strip().replace(" ", " ")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    m = re.search(r"(?i)\s*(dr|cr)\.?$", s)
    if m:  # Dr/Cr suffix is a direction, not a sign; callers that need it read it from the text
        s = s[:m.start()].strip()
    s = _CURRENCY.sub("", s).strip().rstrip("/-").strip()
    s = s.replace(" ", "")
    if s.startswith("-"):
        neg, s = True, s[1:]
    if not s or not _MONEY_BODY.match(s):
        return None
    try:
        value = Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None
    paise = int((value * 100).to_integral_value())
    return -paise if neg else paise


def looks_like_money(tok: str) -> bool:
    t = _CURRENCY.sub("", ascii_digits(tok).strip().strip(":")).rstrip("/-")
    return bool(re.search(r"\d", t)) and ("," in t or "." in t) and parse_money(t) is not None


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
DATE_PATTERNS = [
    re.compile(r"\b(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4}|\d{2})\b"),            # 31/03/2026 (day first, India)
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),                                 # ISO
    re.compile(r"\b(\d{1,2})[\s\-]([A-Za-z]{3,9})[\s\-,]*(\d{4}|\d{2})\b"),     # 31-Mar-2026, 31 March 2026
]


def parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    s = ascii_digits(str(raw))
    for i, pat in enumerate(DATE_PATTERNS):
        m = pat.search(s)
        if not m:
            continue
        try:
            if i == 0:
                d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            elif i == 1:
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            else:
                mo = _MONTHS.get(m.group(2)[:3].lower())
                if not mo:
                    continue
                d, y = int(m.group(1)), int(m.group(3))
            if y < 100:
                y += 2000
            return date(y, mo, d)
        except ValueError:
            continue
    return None


def parse_id(raw: str | None, pattern: str | None = None) -> str | None:
    if not raw:
        return None
    v = re.sub(r"[\s]", "", ascii_digits(raw)).upper().strip(":.,;")
    if pattern:
        m = re.search(pattern, v)
        return m.group(0) if m else None
    return v or None


_PERIOD_RE = re.compile(r"^(\d{4})-(\d{2})$")
_MONTH_NAMES = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
                "november", "december"]


def text_forms(value: str | None) -> list[str]:
    """Normalised forms under which a canonical text value may be printed. Parsers store a month period
    canonically as `YYYY-MM` (salary slip `pay_period`, GSTR-2B `return_period`); the document prints it as
    "April 2025", "Apr-25", "04/2025" or "042025". Every other value is matched as itself."""
    v = norm_text(value)
    m = _PERIOD_RE.match(str(value or "").strip())
    if not m or not 1 <= int(m.group(2)) <= 12:
        return [v] if v else []
    y, mm = m.group(1), m.group(2)
    name = _MONTH_NAMES[int(mm) - 1]
    return [v] + [norm_text(x) for x in (f"{name} {y}", f"{name[:3]} {y}", f"{name[:3]} {y[2:]}", f"{mm}/{y}",
                                          f"{mm}{y}", f"{y}{mm}")]


def text_in(value: str | None, haystack: str | None) -> bool:
    """Is a text/id value (in any of its printed forms) contained in `haystack`?"""
    h = norm_text(haystack)
    return bool(h) and any(f and f in h for f in text_forms(value))


def values_equal(data_type: str, a, b) -> bool:
    if a is None or b is None:
        return False
    if data_type == "money":
        pa = a if isinstance(a, int) else parse_money(str(a))
        pb = b if isinstance(b, int) else parse_money(str(b))
        return pa is not None and pa == pb
    if data_type == "date":
        da = a if isinstance(a, date) else parse_date(str(a))
        db = b if isinstance(b, date) else parse_date(str(b))
        return da is not None and da == db
    return norm_text(str(a)) == norm_text(str(b)) and norm_text(str(a)) != ""
