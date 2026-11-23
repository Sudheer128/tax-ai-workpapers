"""Synthetic reconciliation data (Indian amounts in paise) and a seeding helper.

Used by tests and usable by demo seeding. All names, GSTINs, TANs and references are fictitious.
"""
import hashlib
import uuid
from datetime import date

from sqlalchemy.orm import Session

from taxai.models import Document, Transaction


def seed_transactions(db: Session, firm_id: uuid.UUID, engagement_id: uuid.UUID, source_kind: str,
                      rows: list[dict], *, doc_type: str | None = None, filename: str | None = None,
                      parser_version: str = "synthetic-1") -> tuple[Document, list[Transaction]]:
    """Create a parsed (status 'ready') Document and its Transaction rows, with page/bbox provenance.
    Row dicts may set any Transaction column; `txn_date` may be an ISO string."""
    name = filename or f"{source_kind}-{uuid.uuid4().hex[:6]}.pdf"
    d = Document(firm_id=firm_id, engagement_id=engagement_id, original_filename=name,
                 storage_key=f"synthetic/{uuid.uuid4().hex}",
                 sha256=hashlib.sha256(name.encode() + uuid.uuid4().bytes).hexdigest(), mime="application/pdf",
                 size_bytes=1000, status="ready", doc_type=doc_type or source_kind, page_count=1)
    db.add(d)
    db.flush()
    out = []
    for i, r in enumerate(rows):
        r = dict(r)
        if isinstance(r.get("txn_date"), str):
            r["txn_date"] = date.fromisoformat(r["txn_date"])
        r.setdefault("direction", "dr")
        r.setdefault("page_no", 1 + i // 40)
        y = 100 + 14 * (i % 40)
        r.setdefault("bbox", [40, y, 560, y + 12])
        r.setdefault("extra", {})
        r["extra"].setdefault("snippet", f"{r.get('txn_date')} {r.get('description', '')} {r.get('amount_paise')}")
        t = Transaction(firm_id=firm_id, engagement_id=engagement_id, document_id=d.id, source_kind=source_kind,
                        row_index=i, parser_version=parser_version, **r)
        db.add(t)
        out.append(t)
    db.flush()
    return d, out


# ---------------------------------------------------------------- FY 2025-26 fixtures

def bank_rows() -> list[dict]:
    """Bank statement (bank's view: cr = deposit)."""
    return [
        {"txn_date": "2025-04-03", "description": "NEFT CR SHARMA TRADERS", "amount_paise": 11_800_000,
         "direction": "cr", "reference": "N093251234"},
        {"txn_date": "2025-04-05", "description": "CHQ PAID 000451 GUPTA SUPPLIERS", "amount_paise": 4_720_000,
         "direction": "dr", "reference": "000451"},
        {"txn_date": "2025-04-10", "description": "RTGS CR MEHTA EXPORTS", "amount_paise": 59_000_000,
         "direction": "cr", "reference": "R1004556"},
        {"txn_date": "2025-04-15", "description": "IMPS RENT APRIL", "amount_paise": 3_500_000, "direction": "dr",
         "reference": "IMPS8890"},
        {"txn_date": "2025-04-18", "description": "NEFT CR KAPOOR & SONS", "amount_paise": 2_500_000,
         "direction": "cr", "reference": "N18044321"},
        {"txn_date": "2025-04-18", "description": "NEFT CR KAPOOR & SONS", "amount_paise": 2_500_000,
         "direction": "cr", "reference": "N18044322"},
        {"txn_date": "2025-04-30", "description": "BANK CHARGES INCL GST", "amount_paise": 59_000,
         "direction": "dr"},
    ]


def ledger_rows() -> list[dict]:
    """Books: the bank account ledger (books' view: dr = money in)."""
    return [
        {"txn_date": "2025-04-03", "description": "Sharma Traders receipt", "amount_paise": 11_800_000,
         "direction": "dr", "reference": "N093251234", "account_code": "BANK-HDFC"},
        {"txn_date": "2025-04-05", "description": "Gupta Suppliers chq 451", "amount_paise": 4_720_000,
         "direction": "cr", "reference": "000451", "account_code": "BANK-HDFC"},
        {"txn_date": "2025-04-11", "description": "Mehta Exports receipt", "amount_paise": 50_900_000,
         "direction": "dr", "reference": "R1004556", "account_code": "BANK-HDFC"},
        {"txn_date": "2025-04-16", "description": "Rent April", "amount_paise": 3_500_000, "direction": "cr",
         "reference": "IMPS8890", "account_code": "BANK-HDFC"},
        {"txn_date": "2025-04-19", "description": "Kapoor & Sons receipt", "amount_paise": 2_500_000,
         "direction": "dr", "account_code": "BANK-HDFC"},
        {"txn_date": "2025-04-20", "description": "Kapoor & Sons receipt", "amount_paise": 2_500_000,
         "direction": "dr", "account_code": "BANK-HDFC"},
        {"txn_date": "2025-04-25", "description": "Office supplies paid in cash", "amount_paise": 215_000,
         "direction": "cr", "reference": "V-0042", "account_code": "BANK-HDFC"},
    ]


GSTIN_A = "29AABCS1234F1Z5"  # fictitious
GSTIN_B = "27AAACG5678K1Z3"
GSTIN_C = "07AAFCM9012L1ZQ"


def gstr2b_rows() -> list[dict]:
    """GSTR-2B (supplier-reported ITC). amount = taxable value, tax = IGST+CGST+SGST, extra.tax_period = return
    period (MMYYYY as on the portal)."""
    return [
        {"txn_date": "2025-05-04", "description": "Sharma Steel", "tax_id": GSTIN_A, "reference": "SS/0101",
         "amount_paise": 10_000_000, "tax_paise": 1_800_000, "extra": {"tax_period": "052025"}},
        {"txn_date": "2025-05-09", "description": "Gupta Packaging", "tax_id": GSTIN_B, "reference": "GP-77",
         "amount_paise": 5_000_000, "tax_paise": 900_000, "extra": {"tax_period": "052025"}},
        {"txn_date": "2025-05-20", "description": "Mehta Logistics", "tax_id": GSTIN_C, "reference": "ML/2025/0031",
         "amount_paise": 2_000_000, "tax_paise": 360_000, "extra": {"tax_period": "062025"}},
        {"txn_date": "2025-05-25", "description": "Sharma Steel", "tax_id": GSTIN_A, "reference": "SS/0115",
         "amount_paise": 7_500_000, "tax_paise": 1_350_000, "extra": {"tax_period": "052025"}},
        {"txn_date": "2025-05-28", "description": "Gupta Packaging", "tax_id": GSTIN_B, "reference": "GP-81",
         "amount_paise": 1_200_000, "tax_paise": 216_000, "extra": {"tax_period": "052025"}},
    ]


def purchase_rows() -> list[dict]:
    """Purchase register (books). Invoice numbers formatted differently from 2B on purpose."""
    return [
        {"txn_date": "2025-05-04", "description": "Sharma Steel", "tax_id": GSTIN_A.lower(), "reference": "ss-101",
         "amount_paise": 10_000_000, "tax_paise": 1_800_000, "extra": {"tax_period": "05-2025"}},
        {"txn_date": "2025-05-09", "description": "Gupta Packaging", "tax_id": GSTIN_B, "reference": "GP/77",
         "amount_paise": 5_000_000, "tax_paise": 990_000, "extra": {"tax_period": "05-2025"}},
        {"txn_date": "2025-05-20", "description": "Mehta Logistics", "tax_id": GSTIN_C, "reference": "ML/2025/31",
         "amount_paise": 2_000_000, "tax_paise": 360_000, "extra": {"tax_period": "05-2025"}},
        {"txn_date": "2025-05-25", "description": "Sharma Steel", "tax_id": GSTIN_A, "reference": "SS/115",
         "amount_paise": 8_000_000, "tax_paise": 1_440_000, "extra": {"tax_period": "05-2025"}},
        {"txn_date": "2025-05-30", "description": "Patel Hardware", "tax_id": "24AAJCP3456M1Z8",
         "reference": "PH-9", "amount_paise": 300_000, "tax_paise": 54_000, "extra": {"tax_period": "05-2025"}},
    ]


TAN_A = "BLRA12345B"  # fictitious TANs
TAN_B = "MUMB67890C"


def tds_26as_rows() -> list[dict]:
    """Form 26AS Part A: amount paid/credited + TDS, per credit date."""
    return [
        {"txn_date": "2025-05-15", "description": "Infotech Pvt Ltd", "tax_id": TAN_A, "section": "194J",
         "amount_paise": 5_000_000, "tax_paise": 500_000, "direction": "cr"},
        {"txn_date": "2025-06-15", "description": "Infotech Pvt Ltd", "tax_id": TAN_A, "section": "194J",
         "amount_paise": 5_000_000, "tax_paise": 500_000, "direction": "cr"},
        {"txn_date": "2025-08-10", "description": "Global Builders", "tax_id": TAN_B, "section": "194C",
         "amount_paise": 20_000_000, "tax_paise": 200_000, "direction": "cr"},
        {"txn_date": "2025-11-05", "description": "Infotech Pvt Ltd", "tax_id": TAN_A, "section": "194J",
         "amount_paise": 3_000_000, "tax_paise": 300_000, "direction": "cr"},
    ]


def tds_books_rows() -> list[dict]:
    """Books: professional fee receipts with TDS receivable (one invoice for Q1 booked as a single entry)."""
    return [
        {"txn_date": "2025-06-30", "description": "Infotech fees Q1", "tax_id": TAN_A, "section": "194-J",
         "amount_paise": 10_000_000, "tax_paise": 1_000_000, "direction": "cr"},
        {"txn_date": "2025-08-10", "description": "Global Builders contract", "tax_id": TAN_B, "section": "Sec 194C",
         "amount_paise": 20_000_000, "tax_paise": 400_000, "direction": "cr"},
        {"txn_date": "2026-01-20", "description": "Northwind consulting", "tax_id": "DELN11111D", "section": "194J",
         "amount_paise": 1_500_000, "tax_paise": 150_000, "direction": "cr"},
    ]
