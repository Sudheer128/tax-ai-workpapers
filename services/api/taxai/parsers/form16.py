"""Form 16 (Part A TDS certificate + Part B salary computation), native PDF / text layer.

Quarterly Part A rows become `form16` transactions (amount paid, TDS in tax_paise, receipt no. as reference).
Checks: quarterly rows sum to the printed total; Part A TDS total = Part B tax deducted."""
import re

from taxai.parsers.base import ParseResult
from taxai.parsers.common import AMT, PAN_RE, TAN_RE, Parser, check_equal, pdf_txn, safe_money
from taxai.parsers.layout import extract_table
from taxai.parsers.money import ay_to_fy
from taxai.parsers.source import Source, pdf_field

SPEC = {"quarter": ["Quarter", "Quarter(s)"], "receipt": ["Receipt Number", "Receipt Numbers", "Receipt No"],
        "amount": ["Amount Paid/Credited", "Amount paid/credited", "Amount of Salary Paid"],
        "tds": ["Tax Deducted", "Amount of tax deducted"], "deposited": ["Tax Deposited", "Amount of tax deposited/remitted"]}


class Form16Parser(Parser):
    doc_type = "form16"
    formats = ("pdf", "image")
    source_kind = "form16"
    keywords = [(r"form\s*(?:no\.?)?\s*16\b", 0.6), (r"section\s+203", 0.2), (r"TAN\s+of\s+the\s+Deductor", 0.15),
                (r"gross\s+salary|salaries", 0.1), (r"part\s+b", 0.05)]
    expected = {"employer_name": False, "employer_tan": True, "employee_pan": True, "assessment_year": True,
                "gross_salary": True, "tds_total": True}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        pdf_field(res, src, "employer_name", r"Name\s+of\s+the\s+Employer\s*:?\s*(.+)$")
        pdf_field(res, src, "employee_name", r"Name\s+of\s+the\s+Employee\s*:?\s*(.+)$")
        pdf_field(res, src, "employer_pan", r"PAN\s+of\s+the\s+Deductor\s*:?\s*" + PAN_RE.pattern, "id")
        pdf_field(res, src, "employer_tan", r"TAN\s+of\s+the\s+Deductor\s*:?\s*" + TAN_RE.pattern, "id")
        pdf_field(res, src, "employee_pan", r"PAN\s+of\s+the\s+Employee\s*:?\s*" + PAN_RE.pattern, "id")
        if not pdf_field(res, src, "assessment_year", r"Assessment\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year"):
            pdf_field(res, src, "tax_year", r"Tax\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
        pdf_field(res, src, "period_from", r"From\s+(\d{1,2}[-/.]\d{1,2}[-/.]\d{4})\s+To", "date")
        pdf_field(res, src, "period_to", r"From\s+\S+\s+To\s+(\d{1,2}[-/.]\d{1,2}[-/.]\d{4})", "date")
        pdf_field(res, src, "gross_salary", r"Gross\s+Salary.*?" + AMT + r"\s*$", "money")
        pdf_field(res, src, "standard_deduction", r"Standard\s+deduction.*?" + AMT + r"\s*$", "money")
        pdf_field(res, src, "income_chargeable_salaries", r"chargeable\s+under\s+the\s+head\s+Salaries\s*" + AMT, "money")
        pdf_field(res, src, "total_taxable_income", r"Total\s+Taxable\s+Income\s*" + AMT, "money")
        pdf_field(res, src, "tax_payable", r"Net\s+tax\s+payable\s*" + AMT, "money")
        pdf_field(res, src, "tds_part_b", r"Total\s+tax\s+deducted\s*" + AMT, "money")

        rows, specials, _ = extract_table(src.doc, SPEC, numeric={"amount", "tds", "deposited"},
                                          required={"quarter", "amount", "tds"}, start_key="quarter",
                                          is_start=lambda s: bool(re.fullmatch(r"Q[1-4]", s.strip())))
        for r in rows:
            amt, tds = safe_money(r.text("amount")), safe_money(r.text("tds"))
            if amt is None:
                continue
            res.transactions.append(pdf_txn(r, "amount", source_kind="form16", row_index=len(res.transactions),
                                            txn_date=None, description=f"Salary {r.text('quarter')}", amount_paise=amt,
                                            direction="cr", tax_paise=tds, section="192",
                                            reference=r.text("receipt") or None, tax_id=res.value("employer_tan"),
                                            counterparty=res.value("employer_name"),
                                            extra={"quarter": r.text("quarter"),
                                                   "tds_deposited_paise": safe_money(r.text("deposited"))}))
        # FY quarter as recon reads it (`extra.period` = "2025-26-Q1"): the rows carry no date, so without it
        # form16_vs_26as cannot aggregate Form 16 and 26AS by TAN + section + quarter.
        fy = (ay_to_fy(res.value("assessment_year")) if res.value("assessment_year") else res.value("tax_year"))
        for t in res.transactions:
            q = (t.extra.get("quarter") or "").strip().upper()
            if fy and re.fullmatch(r"Q[1-4]", q):
                t.extra["period"] = f"{fy}-{q}"
        tot = next((s for s in specials if s.label.lower().startswith("total")), None)
        tds_rows = sum(t.tax_paise or 0 for t in res.transactions)
        amt_rows = sum(t.amount_paise for t in res.transactions)
        if tot is not None:
            from taxai.parsers.source import _typed
            f = _typed("tds_total", "money", tot.text("tds"), False, 0.97, page_no=tot.page_no, bbox=tot.bbox("tds"),
                       snippet=tot.snippet)
            if f:
                res.fields.append(f)
            check_equal(res, "totals_mismatch", "Part A total amount paid", safe_money(tot.text("amount")), amt_rows)
            check_equal(res, "totals_mismatch", "Part A total TDS", res.value("tds_total"), tds_rows, ("tds_total",))
        elif res.field("tds_part_b"):
            f = res.field("tds_part_b")
            from dataclasses import replace
            res.fields.append(replace(f, field_key="tds_total"))
        if res.field("tds_part_b") and res.field("tds_total"):
            check_equal(res, "totals_mismatch", "Part B tax deducted vs Part A total", res.value("tds_part_b"),
                        res.value("tds_total"), ("tds_total",))
        exp = dict(self.expected)
        if res.field("tax_year") and not res.field("assessment_year"):
            exp.update(assessment_year=False, tax_year=True)
        return self.finalize(res, exp)
