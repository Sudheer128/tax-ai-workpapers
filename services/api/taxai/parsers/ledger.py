"""Books / ledger accounts (Tally-style Date | Particulars | Vch Type | Vch No. | Debit | Credit) as CSV, XLSX, PDF.

Direction is as printed in the books: Debit -> "dr", Credit -> "cr". For a bank ledger a Debit is money received
(the bank statement shows it as a deposit / "cr"); reconciliation maps the two conventions.
Checks: opening + debits - credits = closing; printed totals = row sums (F-015)."""
import re

from taxai.parsers.base import ParseResult
from taxai.parsers.common import Parser, check_equal, find_table, iter_rows, pdf_txn, safe_money, tab_txn
from taxai.parsers.layout import extract_table
from taxai.parsers.money import parse_date
from taxai.parsers.source import Source, _typed, add_computed, cell_field, pdf_field

SPEC = {
    "date": ["Date", "Voucher Date", "Vch Date", "Txn Date"],
    "desc": ["Particulars", "Narration", "Description", "Account", "Ledger"],
    "vtype": ["Vch Type", "Voucher Type", "Vch. Type", "Type"],
    "vno": ["Vch No.", "Vch No", "Voucher No", "Voucher No.", "Voucher Number", "Vch. No."],
    "debit": ["Debit", "Dr", "Debit Amount", "Dr Amount"],
    "credit": ["Credit", "Cr", "Credit Amount", "Cr Amount"],
}


class LedgerParser(Parser):
    doc_type = "ledger"
    formats = ("pdf", "image", "csv", "xlsx")
    source_kind = "ledger"
    keywords = [(r"\bledger\b", 0.4), (r"vch\.?\s*type|voucher\s+type", 0.35), (r"vch\.?\s*no|voucher\s+no", 0.15),
                (r"particulars", 0.1), (r"opening\s+balance", 0.05), (r"day\s*book|journal|cash\s*book", 0.2)]
    expected = {"ledger_name": False, "opening_balance": True, "closing_balance": True}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        specials = {}
        if src.is_tabular:
            t = find_table(src, SPEC, {"date", "desc", "debit", "credit"})
            if not t:
                res.warn("no_table", "no ledger header found")
                return self.finalize(res)
            sh, hr, cm = t
            for r in range(0, hr):
                txt = " ".join(str(v) for v in sh.rows[r] if v not in (None, ""))
                if m := re.match(r"(?i)ledger\s*:\s*(.+)", txt):
                    f = cell_field("ledger_name", "text", sh, r, 0)
                    if f:
                        f.value_text = m.group(1).strip()
                        res.fields.append(f)
                elif m := re.match(r"(?i)(\S+)\s+to\s+(\S+)$", txt):
                    for key, val in (("period_from", m.group(1)), ("period_to", m.group(2))):
                        f = cell_field(key, "text", sh, r, 0)
                        if f and parse_date(val):
                            f.data_type, f.value_date, f.value_text = "date", parse_date(val), val
                            res.fields.append(f)
                elif txt and "SYNTHETIC SAMPLE" not in txt.upper() and not res.field("entity_name"):
                    f = cell_field("entity_name", "text", sh, r, 0)
                    if f:
                        res.fields.append(f)
            for row in iter_rows(sh, hr, cm, stop_on_blank=False):
                d = parse_date(row.get("date"))
                dr, cr = safe_money(row.get("debit")), safe_money(row.get("credit"))
                if d is None:
                    label = row.text("desc").lower()
                    key = self._special_key(label)
                    if key:
                        specials[key] = (dr, cr, ("tab", row))
                    continue
                if (dr is None) == (cr is None):
                    res.warn("row_unparsed", f"row {row.r + 1}: needs exactly one of debit/credit")
                    continue
                res.transactions.append(tab_txn(row, source_kind="ledger", row_index=len(res.transactions), txn_date=d,
                                                description=row.text("desc"), amount_paise=abs(dr if dr is not None else cr),
                                                direction="dr" if dr is not None else "cr", reference=row.text("vno") or None,
                                                extra={"voucher_type": row.text("vtype") or None}))
        else:
            pdf_field(res, src, "ledger_name", r"Ledger\s*:\s*(.+)$")
            pdf_field(res, src, "period_from", r"(?:Period\s*:?\s*)?(\d{1,2}-[A-Za-z]{3}-\d{4})\s+to\s+\S+", "date")
            pdf_field(res, src, "period_to", r"(?:Period\s*:?\s*)?\d{1,2}-[A-Za-z]{3}-\d{4}\s+to\s+(\S+)", "date")
            first = next((ln for ln in src.doc.lines if "SYNTHETIC SAMPLE" not in ln.text.upper()), None)
            if first:
                res.fields.append(_typed("entity_name", "text", first.text, False, 0.9, page_no=first.page_no,
                                         bbox=first.bbox, snippet=first.text))
            rows, sps, _ = extract_table(src.doc, SPEC, numeric={"debit", "credit"}, required={"date", "desc", "debit", "credit"},
                                         continuation_keys={"desc"})
            for sp in sps:
                key = self._special_key(sp.text("desc").lower() or sp.label.lower())
                if key:
                    specials[key] = (safe_money(sp.text("debit")), safe_money(sp.text("credit")), ("pdf", sp))
            for r in rows:
                dr, cr = safe_money(r.text("debit")), safe_money(r.text("credit"))
                if (dr is None) == (cr is None):
                    res.warn("row_unparsed", f"page {r.page_no}: '{r.snippet[:60]}'")
                    continue
                res.transactions.append(pdf_txn(r, "debit" if dr is not None else "credit", source_kind="ledger",
                                                row_index=len(res.transactions), txn_date=parse_date(r.text("date")),
                                                description=r.text("desc"), amount_paise=abs(dr if dr is not None else cr),
                                                direction="dr" if dr is not None else "cr", reference=r.text("vno") or None,
                                                extra={"voucher_type": r.text("vtype") or None}))
        self._special_fields(res, specials)
        self._checks(res)
        return self.finalize(res)

    @staticmethod
    def _special_key(label: str) -> str | None:
        if label.startswith("opening balance"):
            return "opening_balance"
        if label.startswith("closing balance"):
            return "closing_balance"
        if label.startswith("total") or label.startswith("grand total"):
            return "total"
        return None

    def _special_fields(self, res, specials):
        for key, (dr, cr, (kind, row)) in specials.items():
            if key == "total":
                for k2, v, col in (("total_debit", dr, "debit"), ("total_credit", cr, "credit")):
                    if v is not None:
                        res.fields.append(self._prov_field(k2, v, kind, row, col))
                continue
            val = (dr or 0) - (cr or 0) if (dr is not None or cr is not None) else None
            if val is not None:
                res.fields.append(self._prov_field(key, val, kind, row, "debit" if dr is not None else "credit"))

    @staticmethod
    def _prov_field(key, paise, kind, row, col):
        from taxai.parsers.base import CONF_EXACT, CONF_TEXT, FieldOut
        if kind == "tab":
            return FieldOut(key, "money", value_text=row.text(col), value_paise=paise, confidence=CONF_EXACT,
                            snippet=f"[{row.ref(col)}] {row.sheet.row_text(row.r)}"[:300])
        return FieldOut(key, "money", value_text=row.text(col), value_paise=paise, confidence=CONF_TEXT,
                        page_no=row.page_no, bbox=row.bbox(col), snippet=row.snippet[:300])

    def _checks(self, res: ParseResult):
        txns = res.transactions
        if not txns:
            return
        dr = sum(t.amount_paise for t in txns if t.direction == "dr")
        cr = sum(t.amount_paise for t in txns if t.direction == "cr")
        if res.field("total_debit"):
            check_equal(res, "totals_mismatch", "total debit", res.value("total_debit"), dr, ("total_debit",))
        else:
            add_computed(res, "total_debit", dr, "sum of debit rows")
        if res.field("total_credit"):
            check_equal(res, "totals_mismatch", "total credit", res.value("total_credit"), cr, ("total_credit",))
        else:
            add_computed(res, "total_credit", cr, "sum of credit rows")
        op, cl = res.value("opening_balance"), res.value("closing_balance")
        if op is not None and cl is not None:
            check_equal(res, "closing_balance_mismatch", "opening + debits - credits vs closing balance", cl, op + dr - cr,
                        ("closing_balance",))
        elif op is not None and cl is None:
            add_computed(res, "closing_balance", op + dr - cr, "opening + debits - credits (no closing printed)", conf=0.6)
