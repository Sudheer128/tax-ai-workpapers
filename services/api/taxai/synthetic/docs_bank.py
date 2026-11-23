"""Bank statements (PDF layouts A/B, CSV, XLSX) and books / ledger (CSV, XLSX, PDF) with planted recon differences."""
import copy
import random
from dataclasses import dataclass
from datetime import date, timedelta

import openpyxl

from taxai.synthetic.pdf import LEFT, ColSpec, PdfBuilder, fmt_inr, fmt_plain
from taxai.synthetic.scenario import Account, Scenario, fy_dates
from taxai.synthetic.types import WATERMARK, SyntheticFile, csv_bytes, xlsx_bytes

HI = {  # Hindi labels for the multilingual pack
    "title": "खाता विवरण", "holder": "खाताधारक", "acct": "खाता संख्या", "ifsc": "आईएफएससी", "from": "अवधि से",
    "to": "तक", "opening": "प्रारंभिक शेष", "closing": "अंतिम शेष", "date": "दिनांक", "desc": "विवरण",
    "ref": "संदर्भ", "debit": "नामे", "credit": "जमा", "balance": "शेष", "total": "कुल",
}


def _txn_truth(acct: Account, cheque_only: bool = False) -> list[dict]:
    """cheque_only: layouts that print only cheque numbers in the reference column."""
    return [{"row_index": i, "txn_date": t.date.isoformat(), "amount_paise": t.amount, "direction": t.direction,
             "balance_paise": t.balance, "description": t.narration,
             "reference": (t.ref if t.category == "cheque" else None) if cheque_only else (t.ref or None)}
            for i, t in enumerate(acct.txns)]


def _bank_fields(sc: Scenario, acct: Account, holder: str) -> dict:
    start, end = fy_dates(sc.fy)
    debits = sum(t.amount for t in acct.txns if t.direction == "dr")
    credits = sum(t.amount for t in acct.txns if t.direction == "cr")
    return {"bank_name": acct.bank_name, "account_masked": acct.masked, "ifsc": acct.ifsc, "account_holder": holder,
            "period_from": start.isoformat(), "period_to": end.isoformat(), "opening_balance": acct.opening,
            "closing_balance": acct.closing, "total_debits": debits, "total_credits": credits}


def holder_of(sc: Scenario, acct: Account) -> str:
    return sc.business.name if acct.kind == "Current" else sc.taxpayer.name


# ---------------------------------------------------------------- PDF layout A (Kaveri-style)

def bank_pdf_a(sc: Scenario, acct: Account, filename: str, *, revised: bool = False, tamper: dict | None = None,
               meta: dict | None = None) -> SyntheticFile:
    start, end = fy_dates(sc.fy)
    holder = holder_of(sc, acct)
    b = PdfBuilder(title=f"{acct.bank_name} statement", author=acct.bank_name, **(meta or {}))
    b.new_page()
    b.heading(acct.bank_name.upper())
    if revised:
        b.line("REVISED STATEMENT - Statement version: 2 (supersedes earlier issue)", bold=True)
    b.kv([("Branch", f"{acct.branch}"), ("IFSC", acct.ifsc), ("Account Holder", holder),
          ("Account No", f"{acct.masked}"), ("Account Type", acct.kind),
          ("Statement Period", f"{start:%d/%m/%Y} to {end:%d/%m/%Y}"),
          ("Opening Balance", fmt_inr(acct.opening)), ("Currency", "INR")])
    b.nl(6)
    cols = [ColSpec("Date", LEFT, 76), ColSpec("Narration", 80, 232, wrap=True), ColSpec("Chq./Ref.No.", 236, 318),
            ColSpec("Value Dt", 322, 356), ColSpec("Withdrawal Amt.", 362, 426, "right"),
            ColSpec("Deposit Amt.", 430, 488, "right"), ColSpec("Closing Balance", 492, 555, "right")]
    rows, fonts = [], {}
    tamper = tamper or {}
    for i, t in enumerate(acct.txns):
        d = tamper.get("dates", {}).get(i, t.date)
        rows.append([f"{d:%d/%m/%y}", t.narration, t.ref, f"{t.value_date:%d/%m/%y}",
                     fmt_inr(t.amount) if t.direction == "dr" else "", fmt_inr(t.amount) if t.direction == "cr" else "",
                     fmt_inr(t.balance)])
        if i in tamper.get("font_rows", ()):
            fonts[(i, 4 if t.direction == "dr" else 5)] = "cour"
    b.table(cols, rows, size=7.5, fonts=fonts)
    debits = [t for t in acct.txns if t.direction == "dr"]
    credits = [t for t in acct.txns if t.direction == "cr"]
    b.nl(6)
    b.line("STATEMENT SUMMARY", bold=True)
    b.kv([("Opening Balance", fmt_inr(acct.opening)),
          ("Total Withdrawals", f"{fmt_inr(tamper.get('total_debits', sum(t.amount for t in debits)))} ({len(debits)} Dr)"),
          ("Total Deposits", f"{fmt_inr(sum(t.amount for t in credits))} ({len(credits)} Cr)"),
          ("Closing Balance", fmt_inr(tamper.get("closing", acct.closing)))])
    b.line("This is a computer generated statement and does not require a signature.", size=7)
    truth = {"doc_type": "bank_statement", "format": "pdf", "layout": "A", "fields": _bank_fields(sc, acct, holder),
             "transactions": _txn_truth(acct)}
    return SyntheticFile(filename, b.finish(), "bank_statement", truth)


# ---------------------------------------------------------------- PDF layout B (Sahyadri-style)

def bank_pdf_b(sc: Scenario, acct: Account, filename: str, *, hindi: bool = False) -> SyntheticFile:
    start, end = fy_dates(sc.fy)
    holder = holder_of(sc, acct)
    b = PdfBuilder(title="Statement of Account", author=acct.bank_name, hindi=hindi)
    hi = hindi and b.hindi_font is not None
    L = (lambda k, en: HI[k] if hi else en)
    b.new_page()
    b.heading(acct.bank_name)
    b.heading(L("title", "STATEMENT OF ACCOUNT"), size=10)
    b.kv([(L("holder", "Customer Name"), f": {holder}"), (L("acct", "Account Number"), f": {acct.masked}"),
          (L("ifsc", "IFSC Code"), f": {acct.ifsc}"), ("Branch", f": {acct.branch}"),
          ("Account Type", f": {acct.kind}"),
          (L("from", "From"), f": {start:%d-%b-%Y}"), (L("to", "To"), f": {end:%d-%b-%Y}")])
    b.nl(6)
    cols = [ColSpec("Sl No", LEFT, 58), ColSpec(L("date", "Tran Date"), 62, 115),
            ColSpec(L("desc", "Particulars"), 120, 290, wrap=True), ColSpec(L("ref", "Cheque No"), 295, 335),
            ColSpec(L("debit", "Debit"), 345, 405, "right"), ColSpec(L("credit", "Credit"), 410, 475, "right"),
            ColSpec(L("balance", "Balance"), 480, 555, "right")]
    bal_label = L("opening", "Balance B/F")
    rows = [["", "", bal_label, "", "", "", f"{fmt_inr(acct.opening)} Cr"]]
    for i, t in enumerate(acct.txns, start=1):
        rows.append([str(i), f"{t.date:%d-%b-%Y}", t.narration, t.ref if t.category == "cheque" else "",
                     fmt_inr(t.amount) if t.direction == "dr" else "", fmt_inr(t.amount) if t.direction == "cr" else "",
                     f"{fmt_inr(t.balance)} Cr"])

    def bal_at(idx: int) -> int:  # idx in rows (0 = B/F)
        return acct.opening if idx <= 0 else acct.txns[idx - 1].balance

    def footer(bld, last):
        bld.text(120, "Carried Forward", size=8, bold=True)
        bld.text(555, f"{fmt_inr(bal_at(last))} Cr", size=8, align="right")
        bld.nl(12)

    def header(bld, nxt):
        bld.text(120, "Brought Forward", size=8, bold=True)
        bld.text(555, f"{fmt_inr(bal_at(nxt - 1))} Cr", size=8, align="right")
        bld.nl(12)

    b.table(cols, rows, page_footer=footer, page_header=header)
    debits = sum(t.amount for t in acct.txns if t.direction == "dr")
    credits = sum(t.amount for t in acct.txns if t.direction == "cr")
    b.text(120, L("total", "Total"), size=8, bold=True)
    b.text(405, fmt_inr(debits), size=8, align="right", bold=True)
    b.text(475, fmt_inr(credits), size=8, align="right", bold=True)
    b.nl(14)
    b.line(f"{L('closing', 'Closing Balance')} : {fmt_inr(acct.closing)} Cr", bold=True)
    b.line("** End of Statement **", size=7)
    truth = {"doc_type": "bank_statement", "format": "pdf", "layout": "B", "language": "hi" if hi else "en",
             "fields": _bank_fields(sc, acct, holder), "transactions": _txn_truth(acct, cheque_only=True)}
    if hindi and not hi:
        truth["limitation"] = "no Devanagari font found; rendered with English labels"
    return SyntheticFile(filename, b.finish(), "bank_statement", truth)


# ---------------------------------------------------------------- CSV / XLSX exports

def bank_csv(sc: Scenario, acct: Account, filename: str, *, hindi: bool = False) -> SyntheticFile:
    start, end = fy_dates(sc.fy)
    holder = holder_of(sc, acct)
    if hindi:
        hdr = [HI["date"], HI["desc"], HI["ref"], HI["debit"], HI["credit"], HI["balance"]]
        pre = [[WATERMARK], ["बैंक", acct.bank_name], [HI["acct"], acct.masked], [HI["holder"], holder],
               [HI["ifsc"], acct.ifsc], [HI["from"], f"{start:%d/%m/%Y}"], [HI["to"], f"{end:%d/%m/%Y}"],
               [HI["opening"], fmt_inr(acct.opening)], []]
        rows = [[f"{t.date:%d/%m/%Y}", t.narration, t.ref, fmt_inr(t.amount) if t.direction == "dr" else "",
                 fmt_inr(t.amount) if t.direction == "cr" else "", fmt_inr(t.balance)] for t in acct.txns]
        post = [[], [HI["closing"], fmt_inr(acct.closing)]]
    else:
        hdr = ["Txn Date", "Value Date", "Description", "Ref No./Cheque No.", "Debit", "Credit", "Balance"]
        pre = [[WATERMARK], ["Bank", acct.bank_name], ["Account Number", acct.masked], ["Account Holder", holder],
               ["IFSC", acct.ifsc], ["Statement From", f"{start:%d/%m/%Y}"], ["Statement To", f"{end:%d/%m/%Y}"],
               ["Opening Balance", fmt_inr(acct.opening)], []]
        rows = [[f"{t.date:%d/%m/%Y}", f"{t.value_date:%d/%m/%Y}", t.narration, t.ref,
                 fmt_inr(t.amount) if t.direction == "dr" else "", fmt_inr(t.amount) if t.direction == "cr" else "",
                 fmt_inr(t.balance)] for t in acct.txns]
        post = [[], ["Closing Balance", fmt_inr(acct.closing)]]
    truth = {"doc_type": "bank_statement", "format": "csv", "language": "hi" if hindi else "en",
             "fields": _bank_fields(sc, acct, holder), "transactions": _txn_truth(acct)}
    return SyntheticFile(filename, csv_bytes(pre + [hdr] + rows + post), "bank_statement", truth)


def bank_xlsx(sc: Scenario, acct: Account, filename: str) -> SyntheticFile:
    start, end = fy_dates(sc.fy)
    holder = holder_of(sc, acct)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Statement"
    for r in [[WATERMARK], ["Bank", acct.bank_name], ["Account Number", acct.masked], ["Account Holder", holder],
              ["IFSC", acct.ifsc], ["Statement From", start], ["Statement To", end],
              ["Opening Balance", acct.opening / 100], []]:
        ws.append(r)
    ws.append(["Date", "Narration", "Chq/Ref Number", "Value Date", "Withdrawal Amount", "Deposit Amount", "Closing Balance"])
    for t in acct.txns:
        ws.append([t.date, t.narration, t.ref, t.value_date, t.amount / 100 if t.direction == "dr" else None,
                   t.amount / 100 if t.direction == "cr" else None, t.balance / 100])
    ws.append([])
    ws.append(["Closing Balance", acct.closing / 100])
    truth = {"doc_type": "bank_statement", "format": "xlsx", "fields": _bank_fields(sc, acct, holder),
             "transactions": _txn_truth(acct)}
    return SyntheticFile(filename, xlsx_bytes(wb), "bank_statement", truth)


# ---------------------------------------------------------------- books / ledger with planted differences

@dataclass
class LedgerEntry:
    date: date
    particulars: str
    vch_type: str
    vch_no: str
    debit: int
    credit: int
    bank_row: int | None


PARTICULARS = {"customer": None, "supplier": None, "cheque": None, "gst": "GST Payable", "charges": "Bank Charges",
               "transfer": "Drawings - Own SB Account", "fd_interest": "Interest on FD", "sb_interest": "Interest on SB",
               "salary": "Salary Received", "rent": "Rent Paid", "upi": "Household Expenses", "atm": "Cash",
               "dividend": "Dividend Income"}


def build_ledger(sc: Scenario, acct: Account) -> tuple[list[LedgerEntry], list[dict], int]:
    """Mirror the bank account into books, then plant labelled differences (truth for RECON tests)."""
    rng = random.Random(f"ledger:{sc.seed}:{sc.fy}:{acct.number}")
    txns = acct.txns
    _, fy_end = fy_dates(sc.fy)
    early = [i for i, t in enumerate(txns) if t.date < fy_end - timedelta(days=40)]
    by_cat = lambda cats: [i for i in early if txns[i].category in cats]  # noqa: E731
    taken: set[int] = set()

    def pick(cands, n):
        out = []
        for i in rng.sample(cands, len(cands)):
            if i not in taken and len(out) < n:
                out.append(i)
                taken.add(i)
        return out

    missing = pick(by_cat({"charges", "sb_interest", "gst"}), 3)
    amount_mm = pick(by_cat({"supplier", "customer"}), 2)
    shift_in = pick(by_cat({"customer", "supplier", "cheque"}), 2)
    shift_out = pick(by_cat({"supplier", "customer"}), 1)
    ambiguous = pick(by_cat({"cheque", "supplier", "rent"}), 1)

    entries: list[LedgerEntry] = []
    vno = {"Receipt": 0, "Payment": 0}
    for i, t in enumerate(txns):
        if i in missing:
            continue
        amt, d = t.amount, t.date
        if i in amount_mm:
            amt = t.amount + rng.choice([100000, -50000, 90000])
        if i in shift_in:
            d = t.date + timedelta(days=rng.choice([1, 2, -1, -2]))
        if i in shift_out:
            d = t.date + timedelta(days=rng.choice([12, 15, -11]))
        part = PARTICULARS.get(t.category) or t.counterparty
        vt = "Receipt" if t.direction == "cr" else "Payment"
        entries.append(LedgerEntry(d, part, vt, "", amt if t.direction == "cr" else 0, amt if t.direction == "dr" else 0, i))
        if i in ambiguous:
            entries.append(LedgerEntry(t.date + timedelta(days=1), "Sundry Creditors - Adjustment", vt, "",
                                       amt if t.direction == "cr" else 0, amt if t.direction == "dr" else 0, None))
    unpresented = []
    for k in range(2):
        d = fy_end - timedelta(days=rng.randint(1, 5))
        payee = rng.choice(sc.suppliers).name
        amt = rng.randint(8000, 45000) * 100
        e = LedgerEntry(d, f"{payee} (Chq {200500 + k} not presented)", "Payment", "", 0, amt, None)
        entries.append(e)
        unpresented.append(e)
    entries.sort(key=lambda e: (e.date, e.vch_type, e.bank_row if e.bank_row is not None else 10 ** 6))
    for e in entries:
        vno[e.vch_type] += 1
        e.vch_no = f"{'R' if e.vch_type == 'Receipt' else 'P'}{vno[e.vch_type]:04d}"
    pos = {id(e): k for k, e in enumerate(entries)}
    row_of = {e.bank_row: k for k, e in enumerate(entries) if e.bank_row is not None}

    def ref(i):
        t = txns[i]
        return {"bank_row": i, "bank_date": t.date.isoformat(), "bank_amount_paise": t.amount, "direction": t.direction}

    disc = []
    for i in missing:
        disc.append({"kind": "missing_in_books", **ref(i), "ledger_row": None})
    for i in amount_mm:
        e = entries[row_of[i]]
        disc.append({"kind": "amount_mismatch", **ref(i), "ledger_row": row_of[i],
                     "ledger_amount_paise": e.debit or e.credit, "diff_paise": (e.debit or e.credit) - txns[i].amount})
    for i in shift_in:
        e = entries[row_of[i]]
        disc.append({"kind": "date_shift_within_window", **ref(i), "ledger_row": row_of[i],
                     "days": (e.date - txns[i].date).days})
    for i in shift_out:
        e = entries[row_of[i]]
        disc.append({"kind": "date_shift_outside_window", **ref(i), "ledger_row": row_of[i],
                     "days": (e.date - txns[i].date).days})
    for i in ambiguous:
        twin = next(k for k, e in enumerate(entries) if e.bank_row is None and e.particulars.startswith("Sundry Creditors"))
        disc.append({"kind": "ambiguous_near_match", **ref(i), "ledger_rows": sorted([row_of[i], twin])})
    for e in unpresented:
        disc.append({"kind": "missing_in_bank", "bank_row": None, "ledger_row": pos[id(e)],
                     "ledger_amount_paise": e.credit, "ledger_date": e.date.isoformat()})
    closing = acct.opening + sum(e.debit - e.credit for e in entries)
    return entries, disc, closing


def _ledger_truth(sc, acct, entries, disc, closing, fmt):
    start, end = fy_dates(sc.fy)
    return {"doc_type": "ledger", "format": fmt, "discrepancies": disc,
            "fields": {"ledger_name": f"{acct.bank_name} - {acct.kind} A/c", "entity_name": sc.business.name,
                       "period_from": start.isoformat(), "period_to": end.isoformat(),
                       "opening_balance": acct.opening, "closing_balance": closing,
                       "total_debit": sum(e.debit for e in entries), "total_credit": sum(e.credit for e in entries)},
            "transactions": [{"row_index": k, "txn_date": e.date.isoformat(), "amount_paise": e.debit or e.credit,
                              "direction": "dr" if e.debit else "cr", "description": e.particulars,
                              "reference": e.vch_no} for k, e in enumerate(entries)]}


def ledger_csv(sc, acct, filename) -> SyntheticFile:
    entries, disc, closing = build_ledger(sc, acct)
    start, end = fy_dates(sc.fy)
    rows = [[WATERMARK], [sc.business.name], [f"Ledger: {acct.bank_name} - {acct.kind} A/c"],
            [f"{start:%d-%b-%Y} to {end:%d-%b-%Y}"], [],
            ["Date", "Particulars", "Vch Type", "Vch No.", "Debit", "Credit"],
            ["", "Opening Balance", "", "", fmt_plain(acct.opening), ""]]
    for e in entries:
        rows.append([f"{e.date:%d-%m-%Y}", e.particulars, e.vch_type, e.vch_no,
                     fmt_plain(e.debit) if e.debit else "", fmt_plain(e.credit) if e.credit else ""])
    rows.append(["", "Total", "", "", fmt_plain(sum(e.debit for e in entries)), fmt_plain(sum(e.credit for e in entries))])
    rows.append(["", "Closing Balance", "", "", fmt_plain(closing), ""])
    return SyntheticFile(filename, csv_bytes(rows), "ledger", _ledger_truth(sc, acct, entries, disc, closing, "csv"))


def ledger_xlsx(sc, acct, filename) -> SyntheticFile:
    entries, disc, closing = build_ledger(sc, acct)
    start, end = fy_dates(sc.fy)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Ledger"
    for r in [[WATERMARK], [sc.business.name], [f"Ledger: {acct.bank_name} - {acct.kind} A/c"],
              [f"{start:%d-%b-%Y} to {end:%d-%b-%Y}"], [],
              ["Date", "Particulars", "Voucher Type", "Voucher No", "Debit", "Credit"],
              [None, "Opening Balance", None, None, acct.opening / 100, None]]:
        ws.append(r)
    for e in entries:
        ws.append([e.date, e.particulars, e.vch_type, e.vch_no, e.debit / 100 if e.debit else None,
                   e.credit / 100 if e.credit else None])
    n = len(entries)
    ws.append([None, "Total", None, None, sum(e.debit for e in entries) / 100, sum(e.credit for e in entries) / 100])
    ws.append([None, "Closing Balance", None, None, closing / 100, None])
    _ = n
    return SyntheticFile(filename, xlsx_bytes(wb), "ledger", _ledger_truth(sc, acct, entries, disc, closing, "xlsx"))


def ledger_pdf(sc, acct, filename) -> SyntheticFile:
    entries, disc, closing = build_ledger(sc, acct)
    start, end = fy_dates(sc.fy)
    b = PdfBuilder(title="Ledger Account", author=sc.business.name)
    b.new_page()
    b.heading(sc.business.name)
    b.line(f"Ledger: {acct.bank_name} - {acct.kind} A/c", bold=True)
    b.line(f"Period: {start:%d-%b-%Y} to {end:%d-%b-%Y}")
    b.nl(4)
    cols = [ColSpec("Date", LEFT, 95), ColSpec("Particulars", 100, 300, wrap=True), ColSpec("Vch Type", 305, 355),
            ColSpec("Vch No.", 360, 400), ColSpec("Debit", 410, 480, "right"), ColSpec("Credit", 485, 555, "right")]
    rows = [["", "Opening Balance", "", "", fmt_inr(acct.opening), ""]]
    for e in entries:
        rows.append([f"{e.date.day}-{e.date:%b-%Y}", e.particulars, e.vch_type, e.vch_no,
                     fmt_inr(e.debit) if e.debit else "", fmt_inr(e.credit) if e.credit else ""])
    rows.append(["", "Total", "", "", fmt_inr(sum(e.debit for e in entries)), fmt_inr(sum(e.credit for e in entries))])
    rows.append(["", "Closing Balance", "", "", fmt_inr(closing), ""])
    b.table(cols, rows)
    return SyntheticFile(filename, b.finish(), "ledger", _ledger_truth(sc, acct, entries, disc, closing, "pdf"))


def revised_account(acct: Account, rng: random.Random) -> tuple[Account, int]:
    """A corrected re-issue of the statement: one entry's amount changed, balances recomputed."""
    a = copy.deepcopy(acct)
    cands = [i for i, t in enumerate(a.txns) if t.category in ("supplier", "customer")]
    i = rng.choice(cands)
    a.txns[i].amount += 25000
    a.txns[i].narration += " REV"
    a.recompute()
    return a, i
