"""Form 16 (Part A TDS certificate + Part B salary computation), native PDF / text layer.

Quarterly Part A rows become `form16` transactions (amount paid, TDS in tax_paise, receipt no. as reference).
Part B lines become non-critical money fields (`PART_B`); a line the certificate does not print produces no field.
Checks: quarterly rows sum to the printed total; Part A TDS total = Part B tax deducted; Part B gross salary =
17(1) + 17(2) + 17(3)."""
import re

from taxai.parsers.base import CONF_TEXT, FieldOut, ParseResult
from taxai.parsers.common import AMT, PAN_RE, TAN_RE, Parser, check_equal, pdf_txn, safe_money
from taxai.parsers.layout import extract_table
from taxai.parsers.money import ay_to_fy
from taxai.parsers.source import Source, field_from_hit, pdf_field

SPEC = {"quarter": ["Quarter", "Quarter(s)"], "receipt": ["Receipt Number", "Receipt Numbers", "Receipt No"],
        "amount": ["Amount Paid/Credited", "Amount paid/credited", "Amount of Salary Paid"],
        "tds": ["Tax Deducted", "Amount of tax deducted"], "deposited": ["Tax Deposited", "Amount of tax deposited/remitted"]}


def _sec(code: str) -> str:
    """'80CCD(1B)' -> regex for "section 80CCD(1B)" / "u/s 80CCD (1B)" that matches neither 80CCD(1) nor 80CCC."""
    body = r"\s*".join(re.escape(c) for c in code)
    return r"(?:section|sec\.?|u/s)\s*" + body + r"(?![\w(])"


# Part B (salary computation) lines: key -> label regex. The value is the last amount on the line (multi-column
# layouts print gross / qualifying / deductible; the deductible amount is last). Keys reuse the ITR export and tax
# calculator names where they mean the same value (`salary_17_1`, `deduction_80c`, ...). Only lines after the
# "PART B" heading are read; the first line with an amount wins.
PART_B: list[tuple[str, str]] = [
    ("salary_17_1", _sec("17(1)")),
    ("perquisites_17_2", _sec("17(2)")),
    ("profits_17_3", _sec("17(3)")),
    ("exemption_10_5", r"travel\s+concession|leave\s+travel|" + _sec("10(5)")),
    ("exemption_10_13a", r"house\s+rent\s+allowance|" + _sec("10(13A)")),
    ("exemption_10_other", r"any\s+other\s+exemptions?\s+(?:under|u/s)"),
    ("exemption_10_total", r"total\s+amount\s+of\s+exemptions?\s+claimed|allowances\s+(?:to\s+the\s+extent\s+)?exempt"),
    ("salary_current_employer", r"salary\s+received\s+from\s+current\s+employer"),
    ("entertainment_allowance", r"entertainment\s+allowance"),
    ("professional_tax", r"tax\s+on\s+employment|professional\s+tax"),
    ("deductions_16_total", r"total\s+amount\s+of\s+deductions?\s+under\s+section\s*16\b"),
    ("house_property_income", r"house\s+property"),
    ("income_other_sources", r"head\s+other\s+sources|income\s+from\s+other\s+sources"),
    ("other_income_reported", r"total\s+amount\s+of\s+other\s+income\s+reported"),
    ("gross_total_income", r"gross\s+total\s+income"),
    ("deduction_80c", _sec("80C")),
    ("deduction_80ccc", _sec("80CCC")),
    ("deduction_80ccd1", _sec("80CCD(1)")),
    ("deduction_80ccd1b", _sec("80CCD(1B)")),
    ("deduction_80ccd2", _sec("80CCD(2)")),
    ("deduction_80d", _sec("80D")),
    ("deduction_80e", _sec("80E")),
    ("deduction_80g", _sec("80G")),
    ("deduction_80tta", _sec("80TTA")),
    ("deduction_80ttb", _sec("80TTB")),
    ("deduction_via_other", r"any\s+other\s+provisions?(?:\(s\))?\s+of\s+chapter\s+VI-?A"),
    ("deduction_via_total", r"aggregate\s+of\s+deductible\s+amounts?|total\s+deductions?\s+under\s+chapter\s+VI-?A"),
    ("tax_on_total_income", r"tax\s+on\s+total\s+income"),
    ("rebate_87a", r"rebate\s+(?:under|u/s)\s+(?:section\s*)?87\s*A"),
    ("surcharge", r"^\W*(?:\d{1,2}\.\s*)?surcharge\b"),
    ("health_education_cess", r"education\s+cess"),
    ("tax_payable_before_relief", r"^\W*(?:\d{1,2}\.\s*)?tax\s+payable\b"),
    ("relief_89", r"relief\s+(?:under|u/s)\s+(?:section\s*)?89\b"),
]
_SECTION_80 = re.compile(r"\b80[A-Z]", re.I)


def _part_b(res: ParseResult, src: Source) -> None:
    head = src.doc.search(r"\bPART\s+B\b", 0)
    after = head.line if head else None
    for key, label in PART_B:
        if res.field(key):
            continue
        for hit in src.doc.search_all(r"(?:" + label + r").*?" + AMT + r"\s*$", after=after):
            # a sub-total naming several sections ("Total deduction under section 80C, 80CCC and 80CCD(1)")
            # is none of them
            if key.startswith("deduction_80") and len(_SECTION_80.findall(hit.snippet)) > 1:
                continue
            f = field_from_hit(key, "money", hit)
            if f is not None:
                res.fields.append(f)
                break


def _regime(res: ParseResult, src: Source) -> None:
    """115BAC regime from "opting out of taxation u/s 115BAC(1A)? Yes" (new regime is the default from FY 2023-24)
    or the earlier "opting for taxation u/s 115BAC? Yes". Derived from the printed Yes / No, which is the evidence."""
    for pat, on_yes in ((r"opt(?:ing|ed)\s+out\s+of\s+taxation\s+u/s\s*115BAC.*?\b(Yes|No)\b", "old"),
                        (r"opt(?:ing|ed)\s+(?:in\s+)?for\s+taxation\s+u/s\s*115BAC.*?\b(Yes|No)\b", "new")):
        hit = src.doc.search(pat)
        if hit:
            on_no = "new" if on_yes == "old" else "old"
            res.fields.append(FieldOut("tax_regime", "text", value_text=on_yes if hit.text.lower() == "yes" else on_no,
                                       confidence=CONF_TEXT, page_no=hit.page_no, bbox=hit.bbox,
                                       snippet=f"derived: from {hit.snippet}"[:300], extractor="derived"))
            return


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
        if not pdf_field(res, src, "gross_salary", r"Gross\s+Salary.*?" + AMT + r"\s*$", "money"):
            # the statutory layout prints "1. Gross Salary" as a heading and the amount on "(d) Total"
            head = src.doc.search(r"Gross\s+Salary", 0)
            if head:
                pdf_field(res, src, "gross_salary", r"^\(?d\)\s*Total\b.*?" + AMT + r"\s*$", "money", after=head.line)
        pdf_field(res, src, "standard_deduction", r"Standard\s+deduction.*?" + AMT + r"\s*$", "money")
        pdf_field(res, src, "income_chargeable_salaries",
                  r"chargeable\s+under\s+the\s+head\s+\W?Salaries\b.*?" + AMT + r"\s*$", "money")
        pdf_field(res, src, "total_taxable_income", r"Total\s+Taxable\s+Income.*?" + AMT + r"\s*$", "money")
        pdf_field(res, src, "tax_payable", r"Net\s+tax\s+payable.*?" + AMT + r"\s*$", "money")
        pdf_field(res, src, "tds_part_b", r"Total\s+tax\s+deducted\s*" + AMT, "money")
        _part_b(res, src)
        _regime(res, src)
        parts = [res.value(k) for k in ("salary_17_1", "perquisites_17_2", "profits_17_3")]
        if parts[0] is not None:
            check_equal(res, "totals_mismatch", "Part B gross salary vs 17(1) + 17(2) + 17(3)",
                        res.value("gross_salary"), sum(p or 0 for p in parts), ("gross_salary",))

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
