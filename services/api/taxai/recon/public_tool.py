"""F-061 public SEO tool: bank statement vs ledger reconciliation checker.

No authentication, no database, nothing stored: both CSVs are parsed in memory, matched by the same pure
engine used in the product, and only a sample discrepancy report is returned with a pathway to the full product.
Abuse limits: file size, row count, and a per-IP rate limit in Redis (skipped when Redis is unavailable).
"""
import csv
import hashlib
import io
import re
import time
from datetime import date, datetime

from fastapi import HTTPException, Request

from taxai.config import get_settings
from taxai.recon import engine
from taxai.recon.money import fmt_inr, parse_rupees

MAX_FILE_BYTES = 256 * 1024
MAX_ROWS = 1000
MAX_LISTED = 50
RATE_LIMIT_PER_MINUTE = 20
RATE_KEY_PREFIX = "taxai:rl:public:bankrec"

RULES = {
    "name": "public_bank_vs_ledger", "left_label": "bank statement", "right_label": "ledger",
    # both files are normalised to the bank's point of view (cr = money in), so directions must agree
    "direction": "same", "amount_tolerance_paise": 0, "date_window_days": 3,
    "mismatch_keys": ["reference"], "mismatch_date_window_days": 10,
    "missing_left_kind": "missing_in_ledger", "missing_right_kind": "missing_in_bank",
    "similarity_min": 60, "max_candidates": 3,
}

CTA = {
    "headline": "Reconcile the whole year, with evidence, in minutes",
    "text": "The full product reads bank statement PDFs and ledgers directly, links every difference to the source "
            "row, tracks review and sign-off, and exports an evidenced Excel workpaper.",
    "signup_url": "/signup?utm_source=bank-rec-tool&utm_medium=seo_tool&utm_campaign=f061",
    "demo_url": "/demo?utm_source=bank-rec-tool&utm_medium=seo_tool&utm_campaign=f061",
}
DISCLAIMER = ("Educational sample check only. Files are processed in memory and not stored. Results are not an "
              "audit opinion; a qualified professional should review any differences.")

# ---------------------------------------------------------------- sample data (synthetic)

SAMPLE_BANK = """Txn Date,Value Date,Description,Ref No./Cheque No.,Withdrawal Amt.,Deposit Amt.,Closing Balance
01/04/2025,01/04/2025,Opening balance b/f,,,,"2,50,000.00"
03/04/2025,03/04/2025,NEFT CR SHARMA TRADERS,N093251234,,"1,18,000.00","3,68,000.00"
05/04/2025,05/04/2025,CHQ PAID 000451 GUPTA SUPPLIERS,000451,"47,200.00",,"3,20,800.00"
07/04/2025,07/04/2025,UPI ELECTRICITY BESCOM,UPI5123,"3,480.00",,"3,17,320.00"
10/04/2025,10/04/2025,RTGS CR MEHTA EXPORTS,R1004556,,"5,90,000.00","9,07,320.00"
12/04/2025,12/04/2025,ATM CASH WDL,ATM771,"20,000.00",,"8,87,320.00"
15/04/2025,15/04/2025,IMPS RENT APRIL,IMPS8890,"35,000.00",,"8,52,320.00"
18/04/2025,18/04/2025,NEFT CR KAPOOR & SONS,N18044321,,"25,000.00","8,77,320.00"
18/04/2025,18/04/2025,NEFT CR KAPOOR & SONS,N18044322,,"25,000.00","9,02,320.00"
30/04/2025,30/04/2025,BANK CHARGES GST,,590.00,,"9,01,730.00"
30/04/2025,30/04/2025,INT CR SAVINGS,,,"1,245.00","9,02,975.00"
"""

SAMPLE_LEDGER = """Date,Particulars,Vch No.,Debit,Credit
03/04/2025,Sharma Traders - receipt,N093251234,"1,18,000.00",
05/04/2025,Gupta Suppliers - chq 451,000451,,"47,200.00"
07/04/2025,Electricity expense,UPI5123,,"3,480.00"
11/04/2025,Mehta Exports - receipt,R1004556,"5,09,000.00",
12/04/2025,Cash withdrawal,ATM771,,"20,000.00"
16/04/2025,Rent April,IMPS8890,,"35,000.00"
19/04/2025,Kapoor & Sons - receipt,,"25,000.00",
20/04/2025,Kapoor & Sons - receipt,,"25,000.00",
25/04/2025,Office supplies - cash,V-0042,,"2,150.00"
"""

# ---------------------------------------------------------------- CSV auto-detect

ALIASES = {
    "date": ["txn date", "transaction date", "tran date", "date", "value date", "posting date", "voucher date",
             "vch date"],
    "description": ["description", "narration", "particulars", "transaction details", "details", "remarks"],
    "reference": ["ref no./cheque no.", "chq/ref no", "chq./ref.no.", "ref no", "reference", "cheque no", "chq no",
                  "utr", "vch no.", "vch no", "voucher no", "ref"],
    "debit": ["withdrawal amt.", "withdrawal amt", "withdrawals", "withdrawal", "debit amount", "debit", "dr"],
    "credit": ["deposit amt.", "deposit amt", "deposits", "deposit", "credit amount", "credit", "cr"],
    "amount": ["amount", "amt", "transaction amount", "value"],
    "type": ["dr/cr", "cr/dr", "type", "txn type"],
}
DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y", "%d-%b-%Y", "%d %b %Y",
                "%d-%b-%y", "%d %b %y", "%d/%b/%Y")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def parse_date(s: str) -> date:
    s = (s or "").strip()
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognised date {s!r}")


def _detect(header: list[str]) -> dict | None:
    cells = [_norm(h) for h in header]
    cols = {}
    for role, names in ALIASES.items():
        for n in names:  # alias order = preference
            if n in cells and cells.index(n) not in cols.values():
                cols[role] = cells.index(n)
                break
    if "date" in cols and ("amount" in cols or ("debit" in cols and "credit" in cols)):
        return cols
    return None


def read_csv(data: bytes, side: str) -> tuple[list[dict], dict, list[str]]:
    """side 'bank': withdrawal = money out (dr), deposit = money in (cr).
    side 'ledger': the bank account in the books, so Debit = money in (cr), Credit = money out (dr).
    A single signed Amount column is read as positive = money in for both."""
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, f"{side} file is larger than {MAX_FILE_BYTES // 1024} KB")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    lines = list(csv.reader(io.StringIO(text), dialect))
    cols, start = None, 0
    for i, row in enumerate(lines[:15]):
        cols = _detect(row)
        if cols:
            start = i + 1
            break
    if not cols:
        raise HTTPException(422, f"{side}: could not find a header row with a date column and amount (or debit and "
                                 f"credit) columns")
    rows, warnings = [], []
    body = [r for r in lines[start:] if any(c.strip() for c in r)]
    if len(body) > MAX_ROWS:
        raise HTTPException(413, f"{side} file has more than {MAX_ROWS} rows; the free checker is limited to "
                                 f"{MAX_ROWS}")
    for n, r in enumerate(body, start=start + 1):
        def cell(role):
            i = cols.get(role)
            return r[i].strip() if i is not None and i < len(r) else ""
        try:
            desc = cell("description")
            if re.search(r"opening balance|closing balance|b/f|c/f", desc, re.I) and not (cell("debit") or
                                                                                          cell("credit")):
                continue
            d = parse_date(cell("date"))
            if "amount" in cols and not (cell("debit") or cell("credit")):
                signed = parse_rupees(cell("amount"))
                if signed is None:
                    raise ValueError("no amount")
                t = _norm(cell("type"))
                if t in ("dr", "debit", "d"):
                    signed = -abs(signed) if side == "bank" else abs(signed)
                elif t in ("cr", "credit", "c"):
                    signed = abs(signed) if side == "bank" else -abs(signed)
            else:
                dr, cr = parse_rupees(cell("debit")), parse_rupees(cell("credit"))
                if not dr and not cr:
                    raise ValueError("no debit or credit amount")
                if dr and cr:
                    raise ValueError("both debit and credit on one row")
                if side == "bank":
                    signed = abs(cr) if cr else -abs(dr)
                else:
                    signed = abs(dr) if dr else -abs(cr)
            if signed == 0:
                continue
            rows.append({"id": f"{side}:{n}", "date": d, "amount_paise": abs(signed),
                         "direction": "cr" if signed > 0 else "dr", "reference": cell("reference") or None,
                         "description": desc, "evidence": {"file": side, "line": n}})
        except ValueError as e:
            if len(warnings) < 20:
                warnings.append(f"{side} line {n}: skipped ({e})")
    if not rows:
        raise HTTPException(422, f"{side}: no usable rows found")
    detected = {role: lines[start - 1][i] for role, i in sorted(cols.items(), key=lambda x: x[1])}
    return rows, {"columns": detected, "rows": len(rows), "header_line": start}, warnings


# ---------------------------------------------------------------- report

def _row_view(rows_by_id: dict, rid: str | None) -> dict | None:
    r = rows_by_id.get(rid) if rid else None
    if not r:
        return None
    return {"line": r["evidence"]["line"], "date": r["date"].isoformat(), "description": r["description"],
            "reference": r["reference"], "direction": "in" if r["direction"] == "cr" else "out",
            "amount_paise": r["amount_paise"], "amount": fmt_inr(r["amount_paise"])}


def report(bank_rows: list[dict], ledger_rows: list[dict], *, sample: bool, detected: dict | None = None,
           warnings: list[str] | None = None) -> dict:
    res = engine.match(bank_rows, ledger_rows, RULES)
    by_id = {r["id"]: r for r in (*bank_rows, *ledger_rows)}
    s = res.summary
    sev = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    excs = sorted(res.exceptions, key=lambda e: (sev[e.severity], -e.amount_paise, e.stable_key))
    discrepancies = [{
        "kind": e.kind, "severity": e.severity, "amount_paise": e.amount_paise, "amount": fmt_inr(e.amount_paise),
        "explanation": e.explanation, "bank_row": _row_view(by_id, e.left_id), "ledger_row": _row_view(by_id, e.right_id),
        "candidates": [{"rank": c["rank"], "row": _row_view(by_id, c["txn_id"]), "similarity": c["similarity"],
                        "diff_paise": c["diff_paise"], "date_diff_days": c["date_diff_days"]}
                       for c in e.candidates],
    } for e in excs[:MAX_LISTED]]
    matches = [{"match_type": m.match_type, "bank_row": _row_view(by_id, m.left_id),
                "ledger_row": _row_view(by_id, m.right_id), "diff_paise": m.diff_paise,
                "date_diff_days": m.date_diff_days, "explanation": m.explanation}
               for m in sorted(res.matches, key=lambda m: (by_id[m.left_id]["date"], m.left_id))[:MAX_LISTED]]
    return {
        "tool": "bank-reconciliation-checker", "sample": sample, "stored": False, "engine_version": res.engine_version,
        "disclaimer": DISCLAIMER,
        "rules": {"date_window_days": RULES["date_window_days"], "amount_tolerance_paise": 0,
                  "note": "Exact amount, dates within ±3 days, then cheque/UTR reference for amount differences. "
                          "Similar descriptions are only suggested, never auto-matched."},
        "detected": detected or {},
        "summary": {
            "bank_rows": s["left"]["count"], "ledger_rows": s["right"]["count"],
            "bank_net_paise": s["left"]["net_paise"], "ledger_net_paise": s["right"]["net_paise"],
            "bank_net": fmt_inr(s["left"]["net_paise"]), "ledger_net": fmt_inr(s["right"]["net_paise"]),
            "difference_paise": s["difference_paise"], "difference": fmt_inr(s["difference_paise"]),
            "matched": s["matched"], "matched_exact": s["matched_exact"], "matched_tolerance": s["matched_tolerance"],
            "discrepancies": s["exceptions"], "discrepancies_by_kind": s["exceptions_by_kind"],
        },
        "matches": matches, "discrepancies": discrepancies,
        "truncated": len(res.exceptions) > MAX_LISTED or len(res.matches) > MAX_LISTED,
        "warnings": warnings or [],
        "cta": CTA,
    }


def run_sample() -> dict:
    b, bd, bw = read_csv(SAMPLE_BANK.encode(), "bank")
    l, ld, lw = read_csv(SAMPLE_LEDGER.encode(), "ledger")
    return report(b, l, sample=True, detected={"bank": bd, "ledger": ld}, warnings=bw + lw)


def run_uploaded(bank: bytes, ledger: bytes) -> dict:
    b, bd, bw = read_csv(bank, "bank")
    l, ld, lw = read_csv(ledger, "ledger")
    return report(b, l, sample=False, detected={"bank": bd, "ledger": ld}, warnings=bw + lw)


# ---------------------------------------------------------------- rate limit

_redis_client = None


def _redis():
    global _redis_client
    if _redis_client is None:
        import redis
        _redis_client = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=0.3, socket_timeout=0.3)
    return _redis_client


def rate_limit(request: Request) -> None:
    """Fixed one-minute window per client IP (hashed in the key). Fails open if Redis is unavailable."""
    import redis
    ip = request.client.host if request.client else "unknown"
    key = f"{RATE_KEY_PREFIX}:{hashlib.sha256(ip.encode()).hexdigest()[:16]}:{int(time.time() // 60)}"
    try:
        r = _redis()
        pipe = r.pipeline()
        pipe.incr(key)
        pipe.expire(key, 120)
        n = pipe.execute()[0]
    except (redis.RedisError, OSError):
        return
    if n > RATE_LIMIT_PER_MINUTE:
        raise HTTPException(429, "too many requests; try again in a minute", headers={"Retry-After": "60"})
