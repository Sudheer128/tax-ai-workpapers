"""Salary slip, rent receipt (English / Hindi labels) and broker capital-gains statements (PDF / CSV).

Salary slips and rent receipts also yield one canonical row each (evidence = the printed total), so the
reconciliation engine can compare them with Form 16 / 26AS and with each other (form16_vs_salary_slips,
rent_vs_hra): a slip row is the month's gross earnings with its TDS; a receipt row is the rent for its period."""
import calendar
import re
from datetime import date

from taxai.parsers.base import ParseResult, TxnOut
from taxai.parsers.common import AMT, PAN_RE, Parser, check_equal, find_table, iter_rows, pdf_txn, safe_money, tab_txn
from taxai.parsers.layout import extract_table
from taxai.parsers.money import parse_date
from taxai.parsers.source import Source, add_computed, pdf_field, tab_field

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], start=1)}


def _lbl(*alts: str) -> str:
    """Label regex accepting 'हिंदी / English', 'English' or 'हिंदी'."""
    return r"(?:[^/\n]*/\s*)?(?:" + "|".join(alts) + r")"


class SalarySlipParser(Parser):
    doc_type = "salary_slip"
    source_kind = "salary_slip"
    formats = ("pdf", "image")
    keywords = [(r"salary\s+slip|pay\s*slip|वेतन\s+पर्ची", 0.7), (r"net\s+pay|शुद्ध\s+वेतन", 0.2),
                (r"earnings|आय", 0.05), (r"provident\s+fund|basic", 0.1)]
    expected = {"employee_name": False, "pay_period": True, "gross_earnings": True, "net_pay": True}
    MONEY = [("basic", _lbl("Basic", "मूल वेतन")), ("hra", _lbl("HRA", "House Rent Allowance", "मकान किराया भत्ता")),
             ("special_allowance", _lbl("Special Allowance", "विशेष भत्ता")),
             ("gross_earnings", _lbl("Gross Earnings", "Total Earnings", "कुल आय")),
             ("provident_fund", _lbl("Provident Fund", "PF", "भविष्य निधि")),
             ("professional_tax", _lbl("Professional Tax", "व्यवसाय कर")),
             ("tds", _lbl(r"Income Tax \(TDS\)", "TDS", "Income Tax", r"आयकर \(टीडीएस\)")),
             ("total_deductions", _lbl("Total Deductions", "कुल कटौती")), ("net_pay", _lbl("Net Pay", "Net Salary", "शुद्ध वेतन"))]

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        first = next((ln for ln in src.doc.lines if "SYNTHETIC SAMPLE" not in ln.text.upper()), None)
        if first:
            from taxai.parsers.source import _typed
            f = _typed("employer_name", "text", first.text, False, 0.9, page_no=first.page_no, bbox=first.bbox, snippet=first.text)
            if f:
                res.fields.append(f)
        pdf_field(res, src, "employee_name", _lbl("Employee Name", "कर्मचारी का नाम") + r"\s*:?\s*(.+)$")
        pdf_field(res, src, "employee_pan", _lbl("Employee PAN", "PAN", "कर्मचारी पैन") + r"\s*:?\s*" + PAN_RE.pattern, "id")
        h = src.doc.search(_lbl("Pay Period", "Pay Month", "वेतन माह") + r"\s*:?\s*([A-Za-z]+)\s+(\d{4})", 0)
        if h:
            m = re.search(r"([A-Za-z]+)\s+(\d{4})\s*$", h.text)
            mo = MONTHS.get(m.group(1).lower()) if m else None
            if mo:
                from taxai.parsers.base import CONF_TEXT, FieldOut
                res.fields.append(FieldOut("pay_period", "text", value_text=f"{m.group(2)}-{mo:02d}", confidence=CONF_TEXT,
                                           page_no=h.page_no, bbox=h.bbox, snippet=h.snippet))
        for key, lbl in self.MONEY:
            pdf_field(res, src, key, r"^" + lbl + r"\s*:?\s*" + AMT + r"\s*$", "money")
        v = {k: res.value(k) for k, _ in self.MONEY}
        earn = [v[k] for k in ("basic", "hra", "special_allowance") if v[k] is not None]
        if earn and v["gross_earnings"] is not None:
            check_equal(res, "totals_mismatch", "gross earnings vs components", v["gross_earnings"], sum(earn), ("gross_earnings",))
        ded = [v[k] for k in ("provident_fund", "professional_tax", "tds") if v[k] is not None]
        if ded and v["total_deductions"] is not None:
            check_equal(res, "totals_mismatch", "total deductions vs components", v["total_deductions"], sum(ded),
                        ("total_deductions",))
        if None not in (v["gross_earnings"], v["total_deductions"], v["net_pay"]):
            check_equal(res, "totals_mismatch", "net pay vs gross - deductions", v["net_pay"],
                        v["gross_earnings"] - v["total_deductions"], ("net_pay",))
        self._row(res, v)
        return self.finalize(res)

    @staticmethod
    def _row(res: ParseResult, v: dict):
        """One row for the month: gross earnings (TDS in tax_paise), dated the last day of the pay period."""
        gross, period = res.field("gross_earnings"), res.value("pay_period")
        if gross is None or not period:
            return
        y, mo = int(period[:4]), int(period[5:7])
        res.transactions.append(TxnOut(
            source_kind="salary_slip", row_index=0, txn_date=date(y, mo, calendar.monthrange(y, mo)[1]),
            description=f"Salary {period}", amount_paise=gross.value_paise, direction="cr", tax_paise=v["tds"],
            section="192", counterparty=res.value("employer_name"), page_no=gross.page_no, bbox=gross.bbox,
            snippet=gross.snippet, extra={"period": period, "basic_paise": v["basic"], "hra_paise": v["hra"],
                                          "net_pay_paise": v["net_pay"]}))


class RentReceiptParser(Parser):
    doc_type = "rent_receipt"
    source_kind = "rent_receipt"
    formats = ("pdf", "image")
    keywords = [(r"rent\s+receipt|किराया\s+रसीद", 0.75), (r"landlord|मकान\s+मालिक", 0.2), (r"\brent\b", 0.1)]
    expected = {"landlord_name": False, "landlord_pan": False, "rent_amount": True, "period_from": True, "period_to": True}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        pdf_field(res, src, "receipt_no", r"^(?:Receipt\s+No\.?|रसीद\s+संख्या)\s*:?\s*(\S+)", "id")
        pdf_field(res, src, "receipt_date", r"^(?:Date|दिनांक)\s*:?\s*(\S+)$", "date")
        pdf_field(res, src, "tenant_name", r"^(?:Received\s+From|Tenant(?:\s+Name)?|किरायेदार)\s*:?\s*(.+)$")
        pdf_field(res, src, "rent_amount", r"^(?:Amount|Rent\s+Amount|राशि)\s*:?\s*(?:Rs\.?|₹|INR)?\s*" + AMT + r"\s*$", "money")
        pdf_field(res, src, "period_from", r"^(?:Period\s+From|अवधि\s+से)\s*:?\s*(\S+)", "date")
        pdf_field(res, src, "period_to", r"^(?:Period\s+To|अवधि\s+तक)\s*:?\s*(\S+)", "date")
        pdf_field(res, src, "property_address", r"^(?:Property\s+Address|Property|संपत्ति)\s*:?\s*(.+)$")
        pdf_field(res, src, "landlord_pan", r"^(?:Landlord\s+PAN|PAN\s+of\s+Landlord|मकान\s+मालिक\s+पैन)\s*:?\s*" + PAN_RE.pattern, "id")
        pdf_field(res, src, "landlord_name", r"^(?:Landlord\s+Name|Landlord|मकान\s+मालिक)\s*:?\s*(?![A-Z]{5}\d{4}[A-Z]\s*$)(.+)$")
        pf, pt = res.value("period_from"), res.value("period_to")
        if pf and pt and pt < pf:
            res.warn("period_inconsistent", f"period ends {pt} before it starts {pf}")
        amt = res.field("rent_amount")
        if amt is not None:  # rent paid (dr) for the period, dated its last day
            res.transactions.append(TxnOut(
                source_kind="rent_receipt", row_index=0, txn_date=pt or res.value("receipt_date"),
                description=f"Rent {pf or '?'} to {pt or '?'}", amount_paise=amt.value_paise, direction="dr",
                reference=res.value("receipt_no"), counterparty=res.value("landlord_name"),
                tax_id=res.value("landlord_pan"), page_no=amt.page_no, bbox=amt.bbox, snippet=amt.snippet,
                extra={"period_from": pf.isoformat() if pf else None, "period_to": pt.isoformat() if pt else None}))
        return self.finalize(res)


class CapitalGainsParser(Parser):
    doc_type = "capital_gains"
    formats = ("pdf", "image", "csv", "xlsx")
    source_kind = "capital_gains"
    keywords = [(r"capital\s+gains?", 0.6), (r"\bISIN\b", 0.2), (r"STCG|LTCG|short\s+term|long\s+term", 0.2),
                (r"sale\s+value|sell\s+value", 0.1)]
    expected = {"client_pan": False, "stcg_total": True, "ltcg_total": True}
    SPEC = {"scrip": ["Scrip", "Scrip Name", "Security", "Security Name"], "isin": ["ISIN"], "qty": ["Qty", "Quantity"],
            "buy_date": ["Buy Date", "Purchase Date"], "cost": ["Buy Value", "Purchase Value", "Cost"],
            "sell_date": ["Sell Date", "Sale Date"], "sale": ["Sell Value", "Sale Value"],
            "gain": ["Gain/Loss", "Gain / Loss", "Profit/Loss"], "term": ["Term", "Type"]}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        if src.is_tabular:
            t = find_table(src, self.SPEC, {"isin", "sale", "gain"})
            if not t:
                res.warn("no_table", "capital gains header not found")
                return self.finalize(res)
            sh, hr, cm = t
            tab_field(res, sh, "broker_name", ["Broker"], max_rows=hr)
            tab_field(res, sh, "client_pan", ["Client PAN", "PAN"], "id", max_rows=hr)
            tab_field(res, sh, "financial_year", ["Financial Year"], "year", max_rows=hr)
            last = hr
            for row in iter_rows(sh, hr, cm):
                last = row.r
                self._add(res, tab_txn, row, row.text, row.get)
            from taxai.parsers.tabular import Sheet
            tail = Sheet(sh.name, [[] for _ in range(last + 1)] + sh.rows[last + 1:])
            for key, labels in (("total_sale_value", ["Total Sale Value"]), ("total_cost", ["Total Cost"]),
                                ("stcg_total", ["Short Term Capital Gain", "STCG"]), ("ltcg_total", ["Long Term Capital Gain", "LTCG"])):
                f = tab_field(res, tail, key, labels, "money")
                if f:
                    f.snippet = f.snippet
        else:
            first = next((ln for ln in src.doc.lines if "SYNTHETIC SAMPLE" not in ln.text.upper()), None)
            if first:
                from taxai.parsers.source import _typed
                f = _typed("broker_name", "text", first.text, False, 0.9, page_no=first.page_no, bbox=first.bbox, snippet=first.text)
                if f:
                    res.fields.append(f)
            pdf_field(res, src, "client_pan", r"(?:Client\s+PAN|PAN)\s*:?\s*" + PAN_RE.pattern, "id")
            pdf_field(res, src, "financial_year", r"Financial\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
            for key, lbl in (("total_sale_value", "Total Sale Value"), ("total_cost", "Total Cost"),
                             ("stcg_total", "Short Term Capital Gain"), ("ltcg_total", "Long Term Capital Gain")):
                pdf_field(res, src, key, lbl + r"\s*:?\s*" + AMT + r"\s*$", "money")
            rows, _, _ = extract_table(src.doc, self.SPEC, numeric={"cost", "sale", "gain"}, required={"isin", "sale", "gain"},
                                       start_key="isin", is_start=lambda s: bool(re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}\d", s.strip())),
                                       continuation_keys={"scrip"}, stop=r"^Total\s+Sale\s+Value")
            for r in rows:
                self._add(res, lambda r_, **kw: pdf_txn(r_, "sale", **kw), r, r.text, r.text)
        self._checks(res)
        return self.finalize(res)

    def _add(self, res, mk, row, text, get):
        sale = safe_money(get("sale"))
        if sale is None:
            return
        term = text("term").upper()
        res.transactions.append(mk(row, source_kind="capital_gains", row_index=len(res.transactions),
                                   txn_date=parse_date(get("sell_date")), description=text("scrip"),
                                   amount_paise=abs(sale), direction="cr", reference=text("isin") or None,
                                   extra={"isin": text("isin") or None, "quantity": text("qty") or None,
                                          "buy_date": str(parse_date(get("buy_date")) or "") or None,
                                          "cost_paise": safe_money(get("cost")), "gain_paise": safe_money(get("gain")),
                                          "term": "LTCG" if term.startswith("L") else "STCG" if term.startswith("S") else None}))

    def _checks(self, res: ParseResult):
        tx = res.transactions
        if not tx:
            return
        for t in tx:
            c, g = t.extra.get("cost_paise"), t.extra.get("gain_paise")
            if c is not None and g is not None and t.amount_paise - c != g:
                res.warn("totals_mismatch", f"row {t.row_index + 1}: sale - cost != gain/loss")
        sums = {"total_sale_value": sum(t.amount_paise for t in tx), "total_cost": sum(t.extra.get("cost_paise") or 0 for t in tx),
                "stcg_total": sum(t.extra.get("gain_paise") or 0 for t in tx if t.extra.get("term") == "STCG"),
                "ltcg_total": sum(t.extra.get("gain_paise") or 0 for t in tx if t.extra.get("term") == "LTCG")}
        for k, v in sums.items():
            if res.field(k):
                check_equal(res, "totals_mismatch", k.replace("_", " "), res.value(k), v, (k,))
            else:
                add_computed(res, k, v, "sum of rows")
