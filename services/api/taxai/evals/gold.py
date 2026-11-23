"""Gold sets: on-disk format, loaders and the built-in synthetic packs.

On-disk pack = a directory with the files plus `truth.json`:
{
  "pack": "my-pack",
  "documents": [
    {"file": "stmt.pdf", "doc_type": "bank_statement", "language": "en",
     "fields": {"closing_balance": "1,23,456.00", "account_number": "50100123456789"},
     "critical": ["closing_balance"]}            # optional; default = catalogue critical fields
  ]
}
Money truth values are strings as printed ("1,23,456.00") or integer paise under a `<key>_paise` name.
All built-in data is synthetic (names, PANs, GSTINs and account numbers are made up).
"""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

INDIC_FONT_CANDIDATES = ["C:/Windows/Fonts/Nirmala.ttc", "C:/Windows/Fonts/Nirmala.ttf",
                         "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"]


@dataclass
class GoldDoc:
    filename: str
    data: bytes
    doc_type: str
    language: str = "en"
    fields: dict = field(default_factory=dict)
    critical: list | None = None


def indic_font() -> str | None:
    env = os.environ.get("TAXAI_INDIC_FONT")
    for f in ([env] if env else []) + INDIC_FONT_CANDIDATES:
        if f and Path(f).exists():
            return f
    return None


def pdf(lines: list[str], fontfile: str | None = None, pages: list[list[str]] | None = None) -> bytes:
    import pymupdf as fitz
    doc = fitz.open()
    for page_lines in pages or [lines]:
        page = doc.new_page()
        y = 72
        for line in page_lines:
            kw = {"fontfile": fontfile, "fontname": "indic"} if fontfile else {}
            page.insert_text((72, y), line, fontsize=10, **kw)
            y += 14
    return doc.tobytes()


def _bank_rows():
    return ["Date  Narration  Withdrawal  Deposit  Balance",
            "02/04/2025  NEFT SALARY ACME LTD   50,000.00  1,50,000.00",
            "05/04/2025  UPI RENT  25,000.00   1,25,000.00",
            "20/04/2025  ATM CASH  1,544.00   1,23,456.00"]


BUILTIN = [
    ("bank_statement_en.pdf", "bank_statement", "en",
     ["Sample Bank Ltd - Statement of Account", "Account Holder: Ravi Kumar", "Account Number: 50100123456789",
      "IFSC Code: SAMP0001234", "Statement Period: 01/04/2025 to 30/04/2025", "Opening Balance: 1,00,000.00",
      *_bank_rows(), "Closing Balance: 1,23,456.00", "Page 1 of 1"],
     {"account_number": "50100123456789", "opening_balance": "1,00,000.00", "closing_balance": "1,23,456.00"}),
    ("form16_en.pdf", "form16", "en",
     ["FORM NO. 16", "Certificate under section 203 of the Income-tax Act, 1961", "Part A",
      "TAN of the Deductor: MUMA12345B", "PAN of the Employee: ABCPK1234F", "Assessment Year 2026-27",
      "Gross Salary: 12,50,000.00", "Total Taxable Income: 11,00,000.00", "Total Tax Deducted: 1,12,320.00"],
     {"employer_tan": "MUMA12345B", "employee_pan": "ABCPK1234F", "gross_salary": "12,50,000.00",
      "tds_deducted": "1,12,320.00"}),
    ("invoice_en.pdf", "invoice", "en",
     ["TAX INVOICE", "Invoice No: INV/2025/0042", "Invoice Date: 15/05/2025", "Supplier GSTIN: 27ABCDE1234F1Z5",
      "Bill To: Ravi Kumar", "HSN 9983 Consulting services", "Taxable Value: 50,000.00", "Total Tax: 9,000.00",
      "Grand Total: 59,000.00"],
     {"invoice_number": "INV/2025/0042", "invoice_date": "15/05/2025", "supplier_gstin": "27ABCDE1234F1Z5",
      "total_amount": "59,000.00"}),
    ("salary_slip_en.pdf", "salary_slip", "en",
     ["SALARY SLIP", "Employee: Ravi Kumar", "Pay Period: April 2025", "Earnings  Basic 60,000.00  HRA 24,000.00",
      "Gross Earnings: 1,04,166.00", "Total Deductions: 14,166.00", "Net Pay: 90,000.00"],
     {"gross_earnings": "1,04,166.00", "net_pay": "90,000.00"}),
    ("rent_receipt_en.pdf", "rent_receipt", "en",
     ["RENT RECEIPT", "Received with thanks from Ravi Kumar", "Rent Amount: 25,000.00",
      "For the month of April 2025", "Landlord Name: Sunita Rao", "PAN of Landlord: AAAPR1234C"],
     {"rent_amount": "25,000.00"}),
    ("form26as_en.pdf", "form26as", "en",
     ["Form 26AS - Annual Tax Statement", "Permanent Account Number (PAN): ABCPK1234F", "Assessment Year 2026-27",
      "Part A - Details of Tax Deducted at Source", "Total Tax Deducted: 1,12,320.00"],
     {"pan": "ABCPK1234F", "total_tds": "1,12,320.00"}),
    ("gstr2b_en.pdf", "gstr2b", "en",
     ["GSTR-2B Auto-drafted ITC Statement", "GSTIN: 27ABCDE1234F1Z5", "Return Period: April 2025",
      "Total ITC Available: 18,000.00"],
     {"gstin": "27ABCDE1234F1Z5", "itc_available": "18,000.00"}),
    ("capital_gains_en.pdf", "capital_gains", "en",
     ["Capital Gains Statement FY 2025-26", "ISIN INE000A01010 Equity units realised",
      "Total Long Term Capital Gain: 1,50,000.00", "Total Short Term Capital Gain: 40,000.00"],
     {"total_ltcg": "1,50,000.00", "total_stcg": "40,000.00"}),
    ("premium_receipt_en.pdf", "investment_proof", "en",
     ["Premium Receipt", "Sample Life Insurance Co.", "Policy Number: LI-12345678", "Premium Amount: 50,000.00",
      "Eligible under Section 80C"],
     {"amount": "50,000.00"}),
    ("ais_en.pdf", "ais", "en",
     ["Annual Information Statement (AIS)", "PAN: ABCPK1234F", "Information Code TDS-192 Salary",
      "Total TDS: 1,12,320.00"],
     {"pan": "ABCPK1234F"}),
]

MULTILINGUAL = [
    ("bank_statement_hi.pdf", "bank_statement", "hi",
     ["खाता विवरण - नमूना बैंक", "खाता संख्या: 50100987654321", "यह आपके खाते का विवरण है और शेष राशि नीचे है",
      "प्रारंभिक शेष: 50,000.00", "अंतिम शेष: 62,500.00"],
     {"account_number": "50100987654321", "opening_balance": "50,000.00", "closing_balance": "62,500.00"}),
    ("bank_statement_mr.pdf", "bank_statement", "mr",
     ["बँक खाते उतारा", "खाते क्रमांक: 50100555566667", "हा आपल्या खात्याचा उतारा आहे आणि शिल्लक रक्कम खाली आहे",
      "सुरुवातीची शिल्लक: 40,000.00", "अखेरची शिल्लक: 45,250.00"],
     {"account_number": "50100555566667", "opening_balance": "40,000.00", "closing_balance": "45,250.00"}),
    ("bank_statement_ta.pdf", "bank_statement", "ta",
     ["வங்கி கணக்கு அறிக்கை", "கணக்கு எண்: 50100111122223", "தொடக்க இருப்பு: 30,000.00", "இறுதி இருப்பு: 31,500.00"],
     {"account_number": "50100111122223", "opening_balance": "30,000.00", "closing_balance": "31,500.00"}),
    ("bank_statement_gu.pdf", "bank_statement", "gu",
     ["બેંક સ્ટેટમેન્ટ", "ખાતા નંબર: 50100333344445", "શરૂઆતની બાકી: 20,000.00", "અંતિમ બાકી: 22,000.00"],
     {"account_number": "50100333344445", "opening_balance": "20,000.00", "closing_balance": "22,000.00"}),
]


def builtin(name: str) -> list[GoldDoc]:
    if name == "builtin":
        return [GoldDoc(f, pdf(lines), dt, lang, truth) for f, dt, lang, lines, truth in BUILTIN]
    if name == "multilingual":
        font = indic_font()
        if not font:
            return []  # cannot render Indian scripts on this machine; reported as an empty pack
        return [GoldDoc(f, pdf(lines, font), dt, lang, truth) for f, dt, lang, lines, truth in MULTILINGUAL]
    raise KeyError(name)


def from_dir(path: str | Path) -> list[GoldDoc]:
    root = Path(path)
    truth = json.loads((root / "truth.json").read_text(encoding="utf-8"))
    return [GoldDoc(d["file"], (root / d["file"]).read_bytes(), d["doc_type"], d.get("language", "en"),
                    d.get("fields", {}), d.get("critical")) for d in truth["documents"]]


def write_dir(docs: list[GoldDoc], path: str | Path, pack: str) -> Path:
    root = Path(path)
    root.mkdir(parents=True, exist_ok=True)
    for d in docs:
        (root / d.filename).write_bytes(d.data)
    (root / "truth.json").write_text(json.dumps({"pack": pack, "documents": [
        {"file": d.filename, "doc_type": d.doc_type, "language": d.language, "fields": d.fields,
         **({"critical": d.critical} if d.critical is not None else {})} for d in docs]}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return root


def from_synthetic(name: str) -> list[GoldDoc] | None:
    """DOCAI-A's generator, when installed: SyntheticFile(filename, data, doc_type, truth)."""
    try:
        import importlib
        syn = importlib.import_module("taxai.synthetic")
        files = syn.generate(name)
    except Exception:
        return None
    docs = []
    for f in files or []:
        truth = getattr(f, "truth", None) or {}
        flds = truth.get("fields") if isinstance(truth.get("fields"), dict) else {
            k: v for k, v in truth.items() if isinstance(v, (str, int)) and not isinstance(v, bool)}
        docs.append(GoldDoc(f.filename, f.data, f.doc_type, truth.get("language", "en"), flds, truth.get("critical")))
    return docs or None


def load(pack: str) -> list[GoldDoc]:
    """Directory path -> builtin pack -> taxai.synthetic pack (in that order)."""
    if Path(pack).is_dir() and (Path(pack) / "truth.json").exists():
        return from_dir(pack)
    if pack in ("builtin", "multilingual"):
        docs = builtin(pack)
        if pack == "multilingual" and not docs:
            docs = from_synthetic(pack) or []
        return docs
    docs = from_synthetic(pack)
    if docs is None:
        raise KeyError(f"unknown eval pack '{pack}' (not a directory, builtin pack, or taxai.synthetic pack)")
    return docs
