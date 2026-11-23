"""Bank statements: native PDF (any column layout with recognisable headers, multi-page, wrapped narrations,
brought/carried-forward rows, Dr/Cr balance suffixes, Hindi labels) and CSV / XLSX exports.

Checks (F-015): running balance row by row, opening + credits - debits = closing, printed totals = row sums,
carried-forward = last balance on the page; out-of-sequence dates are reported (tamper hint, informational)."""
import re

from taxai.parsers.base import CONF_WEAK, ParseResult
from taxai.parsers.common import AMT, Parser, check_equal, find_table, fmt, iter_rows, pdf_txn, safe_money, tab_txn
from taxai.parsers.layout import extract_table
from taxai.parsers.money import parse_date
from taxai.parsers.source import Source, add_computed, cell_field, pdf_field, tab_field

SPEC = {
    "date": ["Date", "Txn Date", "Tran Date", "Transaction Date", "Posting Date", "दिनांक"],
    "desc": ["Narration", "Particulars", "Description", "Remarks", "Transaction Details", "Transaction Remarks", "विवरण"],
    "ref": ["Chq./Ref.No.", "Chq/Ref Number", "Ref No./Cheque No.", "Cheque No", "Chq No", "Cheque Number",
            "Reference No", "Ref No", "Reference", "संदर्भ"],
    "vdate": ["Value Dt", "Value Date"],
    "debit": ["Withdrawal Amt.", "Withdrawal Amount", "Withdrawal Amt", "Withdrawals", "Debit", "Debit Amount",
              "Dr Amount", "नामे"],
    "credit": ["Deposit Amt.", "Deposit Amount", "Deposit Amt", "Deposits", "Credit", "Credit Amount", "Cr Amount", "जमा"],
    "balance": ["Closing Balance", "Balance", "Running Balance", "Available Balance", "शेष"],
    "sl": ["Sl No", "Sr No", "S No", "Sl. No."],
}
NUMERIC = {"debit", "credit", "balance"}

L_OPEN = r"(?:Opening\s+Balance|Balance\s+B/?F|प्रारंभिक\s+शेष)"
L_CLOSE = r"(?:Closing\s+Balance|Closing\s+Bal|अंतिम\s+शेष)"


class BankStatementParser(Parser):
    doc_type = "bank_statement"
    formats = ("pdf", "image", "csv", "xlsx", "txt")
    source_kind = "bank"
    keywords = [(r"statement\s+of\s+account|account\s+statement|bank\s+statement|खाता\s+विवरण", 0.45),
                (r"\bIFSC\b|आईएफएससी", 0.2), (r"withdrawal|\bdebit\b|नामे", 0.1), (r"deposit|\bcredit\b|जमा", 0.1),
                (r"closing\s+balance|opening\s+balance|balance\s+b/f|प्रारंभिक\s+शेष", 0.25), (r"\bbank\b", 0.1),
                (r"narration|value\s+d", 0.1)]
    expected = {"bank_name": False, "account_masked": True, "period_from": False, "period_to": False,
                "opening_balance": True, "closing_balance": True}

    def detect(self, src: Source) -> float:
        s = super().detect(src)
        if re.search(r"vch\s*type|voucher|ledger:", src.text[:20000], re.I):
            s -= 0.4
        return max(s, 0.0)

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        if src.is_tabular:
            self._parse_tab(src, res)
        else:
            self._parse_pdf(src, res)
        self._checks(res)
        return self.finalize(res)

    # ------------------------------------------------------------ PDF
    def _parse_pdf(self, src: Source, res: ParseResult):
        pdf_field(res, src, "bank_name", r"^((?:[A-Z][\w&.-]*\s+){0,6}(?:Bank|BANK)\b[\w .&-]*)$", "text", page=1)
        pdf_field(res, src, "account_masked", r"(?:Account\s*(?:No|Number)\.?|A/c\s*No\.?|खाता\s+संख्या)\s*:?\s*([Xx*]+\d{3,6}|\d{9,18})", "id")
        pdf_field(res, src, "ifsc", r"\b([A-Z]{4}0[A-Z0-9]{6})\b", "id")
        pdf_field(res, src, "account_holder", r"(?:Account\s+Holder|Customer\s+Name|Account\s+Name|खाताधारक)\s*:?\s*(.+)$", "text")
        if not pdf_field(res, src, "period_from", r"(?:Statement\s+Period|Period)\s*:?\s*(\S+)\s+to\s+\S+", "date"):
            pdf_field(res, src, "period_from", r"^(?:From|अवधि\s+से)\s*:?\s*(\S+)", "date")
        if not pdf_field(res, src, "period_to", r"(?:Statement\s+Period|Period)\s*:?\s*\S+\s+to\s+(\S+)", "date"):
            pdf_field(res, src, "period_to", r"^(?:To|तक)\s*:?\s*(\S+)", "date")
        pdf_field(res, src, "opening_balance", L_OPEN + r"\s*:?\s*" + AMT + r"\s*$", "money")
        pdf_field(res, src, "closing_balance", L_CLOSE + r"\s*:?\s*" + AMT + r"\s*$", "money")
        pdf_field(res, src, "total_debits", r"Total\s+(?:Withdrawals|Debits)\s*:?\s*" + AMT, "money")
        pdf_field(res, src, "total_credits", r"Total\s+(?:Deposits|Credits)\s*:?\s*" + AMT, "money")

        rows, specials, _ = extract_table(src.doc, SPEC, numeric=NUMERIC, required={"date", "desc", "balance"},
                                          continuation_keys={"desc"})
        self._page_last: dict[int, int] = {}
        for sp in specials:
            label = sp.label.lower()
            bal = safe_money(sp.text("balance"))
            if ("b/f" in label or "प्रारंभिक" in label) and not res.field("opening_balance") and bal is not None:
                self._special_field(res, "opening_balance", sp, "balance")
            elif re.match(r"(?i)total|कुल", label):
                if not res.field("total_debits") and sp.text("debit"):
                    self._special_field(res, "total_debits", sp, "debit")
                if not res.field("total_credits") and sp.text("credit"):
                    self._special_field(res, "total_credits", sp, "credit")
        for i, r in enumerate(rows):
            d = parse_date(r.text("date"))
            dr, cr = safe_money(r.text("debit")), safe_money(r.text("credit"))
            bal = safe_money(r.text("balance"))
            if (dr is None) == (cr is None):
                res.warn("row_unparsed", f"page {r.page_no}: cannot tell debit/credit in '{r.snippet[:80]}'")
                continue
            amt, direction = (dr, "dr") if dr is not None else (cr, "cr")
            if amt < 0:
                amt, direction = -amt, ("cr" if direction == "dr" else "dr")
            extra = {"value_date": parse_date(r.text("vdate")).isoformat() if parse_date(r.text("vdate")) else None}
            if r.bbox("balance"):
                extra["balance_bbox"] = r.bbox("balance")
            res.transactions.append(pdf_txn(r, "debit" if direction == "dr" else "credit", source_kind="bank",
                                            row_index=len(res.transactions), txn_date=d, description=r.text("desc"),
                                            amount_paise=amt, direction=direction, balance_paise=bal,
                                            reference=r.text("ref") or None, extra=extra))
        self._forward_checks(res, specials, rows)

    def _special_field(self, res, key, sp, col):
        from taxai.parsers.source import _typed
        f = _typed(key, "money", sp.text(col), False, 0.97, page_no=sp.page_no, bbox=sp.bbox(col), snippet=sp.snippet[:300])
        if f:
            res.fields.append(f)

    def _forward_checks(self, res: ParseResult, specials, rows):
        last_by_page: dict[int, int] = {}
        for r in rows:
            b = safe_money(r.text("balance"))
            if b is not None:
                last_by_page[r.page_no] = b
        pages = sorted(last_by_page)
        for sp in specials:
            label = sp.label.lower()
            bal = safe_money(sp.text("balance"))
            if bal is None:
                continue
            if "carried" in label or label == "c/f":
                exp = last_by_page.get(sp.page_no)
                if exp is not None and exp != bal:
                    res.warn("carried_forward_mismatch", f"page {sp.page_no}: carried forward {fmt(bal)} but last balance {fmt(exp)}")
            elif "brought" in label:
                prev = [p for p in pages if p < sp.page_no]
                if prev and last_by_page[prev[-1]] != bal:
                    res.warn("carried_forward_mismatch", f"page {sp.page_no}: brought forward {fmt(bal)} but page {prev[-1]} ended at {fmt(last_by_page[prev[-1]])}")

    # ------------------------------------------------------------ CSV / XLSX
    def _parse_tab(self, src: Source, res: ParseResult):
        t = find_table(src, SPEC, {"date", "desc", "balance"})
        if not t:
            res.warn("no_table", "no transaction table header found")
            return
        sh, hr, cm = t
        tab_field(res, sh, "bank_name", ["Bank", "Bank Name", "बैंक"], max_rows=hr)
        tab_field(res, sh, "account_masked", ["Account Number", "Account No", "A/c No", "खाता संख्या"], "id", max_rows=hr)
        tab_field(res, sh, "ifsc", ["IFSC", "IFSC Code", "आईएफएससी"], "id", max_rows=hr)
        tab_field(res, sh, "account_holder", ["Account Holder", "Customer Name", "Account Name", "खाताधारक"], max_rows=hr)
        tab_field(res, sh, "period_from", ["Statement From", "From", "From Date", "अवधि से"], "date", max_rows=hr)
        tab_field(res, sh, "period_to", ["Statement To", "To", "To Date", "तक"], "date", max_rows=hr)
        tab_field(res, sh, "opening_balance", ["Opening Balance", "प्रारंभिक शेष"], "money", max_rows=hr)
        for row in iter_rows(sh, hr, cm, stop_on_blank=False):
            d = parse_date(row.get("date"))
            if d is None:
                label = row.first_text().lower()
                if re.match(r"closing\s+balance|अंतिम\s+शेष", label) and not res.field("closing_balance"):
                    c = next((k for k, v in enumerate(sh.rows[row.r]) if v not in (None, "") and k > 0), None)
                    if c is not None:
                        f = cell_field("closing_balance", "money", sh, row.r, c)
                        if f:
                            res.fields.append(f)
                continue
            dr, cr = safe_money(row.get("debit")), safe_money(row.get("credit"))
            if (dr is None) == (cr is None):
                res.warn("row_unparsed", f"row {row.r + 1}: cannot tell debit/credit")
                continue
            amt, direction = (dr, "dr") if dr is not None else (cr, "cr")
            vd = parse_date(row.get("vdate"))
            res.transactions.append(tab_txn(row, source_kind="bank", row_index=len(res.transactions), txn_date=d,
                                            description=row.text("desc"), amount_paise=abs(amt), direction=direction,
                                            balance_paise=safe_money(row.get("balance")), reference=row.text("ref") or None,
                                            extra={"value_date": vd.isoformat() if vd else None}))

    # ------------------------------------------------------------ cross-checks (F-015)
    def _checks(self, res: ParseResult):
        txns = res.transactions
        if not txns:
            return
        opening = res.value("opening_balance")
        debits = sum(t.amount_paise for t in txns if t.direction == "dr")
        credits = sum(t.amount_paise for t in txns if t.direction == "cr")
        prev = opening
        breaks = 0
        for t in txns:
            if t.balance_paise is None:
                continue
            if prev is not None:
                exp = prev + (t.amount_paise if t.direction == "cr" else -t.amount_paise)
                if exp != t.balance_paise:
                    breaks += 1
                    t.extra["balance_break"] = True
                    res.warn("running_balance_break",
                             f"row {t.row_index + 1} ({t.txn_date}): expected balance {fmt(exp)}, printed {fmt(t.balance_paise)}")
            prev = t.balance_paise
        for a, b in zip(txns, txns[1:]):
            if a.txn_date and b.txn_date and b.txn_date < a.txn_date:
                res.warn("date_out_of_sequence", f"row {b.row_index + 1} dated {b.txn_date} after row {a.row_index + 1} dated {a.txn_date}")
        if not res.field("total_debits"):
            add_computed(res, "total_debits", debits, f"sum of {sum(t.direction == 'dr' for t in txns)} debit rows")
        else:
            check_equal(res, "totals_mismatch", "total debits", res.value("total_debits"), debits, ("total_debits",))
        if not res.field("total_credits"):
            add_computed(res, "total_credits", credits, f"sum of {sum(t.direction == 'cr' for t in txns)} credit rows")
        else:
            check_equal(res, "totals_mismatch", "total credits", res.value("total_credits"), credits, ("total_credits",))
        closing = res.value("closing_balance")
        if opening is not None and closing is not None:
            check_equal(res, "closing_balance_mismatch", "opening + credits - debits vs closing balance",
                        closing, opening + credits - debits, ("closing_balance", "opening_balance"))
        last_bal = next((t.balance_paise for t in reversed(txns) if t.balance_paise is not None), None)
        if closing is not None and last_bal is not None and last_bal != closing:
            res.warn("closing_balance_mismatch", f"last row balance {fmt(last_bal)} differs from closing balance {fmt(closing)}")
            res.downgrade("closing_balance", CONF_WEAK)
        if closing is None and last_bal is not None:
            add_computed(res, "closing_balance", last_bal, "balance of the last row (no closing balance printed)",
                         conf=CONF_WEAK)
        if breaks:
            res.downgrade("closing_balance", CONF_WEAK)
        pf, pt = res.value("period_from"), res.value("period_to")
        if pf and pt:
            out = [t for t in txns if t.txn_date and not (pf <= t.txn_date <= pt)]
            if out:
                res.warn("date_outside_period", f"{len(out)} row(s) dated outside {pf}..{pt}, first row {out[0].row_index + 1}")
