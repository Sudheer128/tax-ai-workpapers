"""Form 26AS (Income-tax Act 1961) and Form 168 (Income-tax Act 2025) annual tax statements.

Formats: TRACES caret-delimited text export and PDF. Year-sensitive (F-021, T-008): the statement's period is
always extracted (`financial_year` + `assessment_year` for 26AS, `tax_year` for Form 168) together with
`form_variant`; the pipeline stage blocks a statement whose period does not match the engagement, so a
wrong-year file is never silently mapped. Part I (TDS) rows -> `26as` transactions; deductor totals reconcile."""
import re

from taxai.parsers.base import CONF_EXACT, FieldOut, ParseResult, TxnOut
from taxai.parsers.common import TAN_RE, Parser, check_equal, pdf_txn, safe_money
from taxai.parsers.layout import extract_table
from taxai.parsers.money import ay_to_fy, fy_to_ay, norm_year, parse_date
from taxai.parsers.source import Source, add_computed, pdf_field

PDF_SPEC = {"sr": ["Sr.", "Sr. No.", "Sr No"], "section": ["Section"], "date": ["Transaction Date"],
            "status": ["Booking", "Status of Booking"], "booking": ["Date of Booking"],
            "amount": ["Amount Paid/Credited", "Amount Paid / Credited"], "tds": ["Tax Deducted"],
            "deposited": ["TDS Deposited"]}


class Form26ASParser(Parser):
    doc_type = "form26as"
    formats = ("pdf", "image", "txt", "csv")
    source_kind = "26as"
    keywords = [(r"26\s*AS", 0.6), (r"form\s*(?:no\.?)?\s*168", 0.6), (r"annual\s+tax\s+statement", 0.4),
                (r"section\s+203AA", 0.2), (r"TDS\s+Deposited", 0.15), (r"status\s+of\s+booking", 0.15)]
    expected = {"pan": True, "financial_year": True, "form_variant": False}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        if src.kind == "pdf" or (src.kind == "image" and src.pages):
            self._parse_pdf(src, res)
        else:
            self._parse_txt(src, res)
        self._period(res)
        self._totals(res)
        return self.finalize(res)

    # ------------------------------------------------------------ period / variant
    def _period(self, res: ParseResult):
        """Normalise the period: 26AS carries FY + AY; Form 168 carries a tax year (= the financial year)."""
        fy, ay, ty = res.value("financial_year"), res.value("assessment_year"), res.value("tax_year")
        variant = "form168" if ty or self._is168 else "form26as"
        res.fields.append(FieldOut("form_variant", "text", value_text=variant, confidence=CONF_EXACT,
                                   snippet="derived: from the statement title / year label", extractor="derived"))
        if ty and not fy:
            f = res.field("tax_year")
            res.fields.append(FieldOut("financial_year", "text", value_text=ty, confidence=f.confidence, page_no=f.page_no,
                                       bbox=f.bbox, snippet=f.snippet))
        elif ay and not fy:
            f = res.field("assessment_year")
            # derived (FY = AY - 1): the box cites the printed assessment year it came from
            res.fields.append(FieldOut("financial_year", "text", value_text=ay_to_fy(ay), confidence=f.confidence,
                                       page_no=f.page_no, bbox=f.bbox, snippet=f"derived: from {f.snippet}"[:500],
                                       extractor="derived"))
        elif fy and ay and fy_to_ay(fy) != ay:
            res.warn("period_inconsistent", f"financial year {fy} does not match assessment year {ay}")
            res.downgrade("financial_year")
        fy = res.value("financial_year")
        if fy:
            bad = [t for t in res.transactions if t.txn_date and _fy_of(t.txn_date) != fy]
            if bad:
                res.warn("date_outside_period", f"{len(bad)} entries dated outside FY {fy}")

    # ------------------------------------------------------------ text export (caret-delimited)
    def _parse_txt(self, src: Source, res: ParseResult):
        lines = src.text.splitlines()
        self._is168 = bool(re.search(r"form\s*(?:no\.?)?\s*168", src.text[:3000], re.I))
        deductor = None
        self._summaries = []
        part1 = False
        for n, line in enumerate(lines, start=1):
            cells = [c.strip() for c in line.split("^")]
            low = line.lower()
            for i, c in enumerate(cells[:-1]):
                key = {"permanent account number (pan)": ("pan", "id"), "financial year": ("financial_year", "year"),
                       "assessment year": ("assessment_year", "year"), "tax year": ("tax_year", "year"),
                       "name of assessee": ("assessee_name", "text")}.get(c.lower())
                if key and not res.field(key[0]) and cells[i + 1]:
                    v = cells[i + 1]
                    f = FieldOut(key[0], "text", value_text=norm_year(v) if key[1] == "year" else
                                 (v.upper() if key[1] == "id" else v), confidence=CONF_EXACT, snippet=f"[line {n}] {line}"[:300])
                    if f.value_text:
                        res.fields.append(f)
            if low.startswith("part-i ") or low.startswith("part-i -") or low.startswith("part i "):
                part1 = True
                continue
            if re.match(r"part-?\s*i{2,3}\b", low):
                part1 = False
                continue
            if not part1 or not line.strip():
                continue
            if cells and cells[0].isdigit() and len(cells) > 2 and TAN_RE.fullmatch(cells[2] or ""):
                nums = [c for c in cells[3:] if c]
                deductor = {"name": cells[1], "tan": cells[2], "line": n, "text": line,
                            "amount": safe_money(nums[0]) if len(nums) > 0 else None,
                            "tds": safe_money(nums[1]) if len(nums) > 1 else None,
                            "deposited": safe_money(nums[2]) if len(nums) > 2 else None, "rows": []}
                self._summaries.append(deductor)
                continue
            if cells[0] == "" and len(cells) >= 10 and cells[1].isdigit() and deductor is not None:
                _, _sr, section, tdate, status, bdate, remarks, amt, tds, dep = cells[:10]
                t = TxnOut(source_kind="26as", row_index=len(res.transactions), txn_date=parse_date(tdate),
                           description=f"{section} {deductor['name']}", amount_paise=abs(safe_money(amt) or 0),
                           direction="cr", tax_paise=safe_money(tds), section=section, tax_id=deductor["tan"],
                           counterparty=deductor["name"], snippet=f"[line {n}] {line}"[:300],
                           extra={"booking_status": status, "booking_date": str(parse_date(bdate) or bdate or ""),
                                  "remarks": None if remarks in ("-", "") else remarks, "tds_deposited_paise": safe_money(dep),
                                  "source_ref": {"line": n}})
                res.transactions.append(t)
                deductor["rows"].append(t)

    # ------------------------------------------------------------ PDF
    def _parse_pdf(self, src: Source, res: ParseResult):
        self._is168 = bool(re.search(r"form\s*(?:no\.?)?\s*168", src.text[:3000], re.I))
        pdf_field(res, src, "pan", r"Permanent\s+Account\s+Number\s*(?:\(PAN\))?\s*:?\s*([A-Z]{5}\d{4}[A-Z])", "id")
        pdf_field(res, src, "assessee_name", r"Name\s+of\s+Assessee\s*:?\s*(.+)$")
        pdf_field(res, src, "financial_year", r"Financial\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
        pdf_field(res, src, "assessment_year", r"Assessment\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
        pdf_field(res, src, "tax_year", r"Tax\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
        # a printed grand total ("Total Tax Deducted: 1,12,320.00") is read with its evidence box; the row
        # sum is then a cross-check (below) instead of a computed substitute
        pdf_field(res, src, "total_tds", r"^\s*Total\s+Tax\s+Deducted\s*(?:\(Rs\.?\))?\s*:\s*(-?[\d,]+\.\d{2})\s*$", "money")
        markers = []
        for h in src.doc.search_all(r"Deductor\s+\d+\s*:\s*(.+?)\s+TAN\s*:\s*([A-Z]{4}\d{5}[A-Z])", 0):
            m = re.search(r"Deductor\s+\d+\s*:\s*(.+?)\s+TAN\s*:\s*([A-Z]{4}\d{5}[A-Z])", h.text)
            markers.append(((h.page_no, h.line.y), {"name": m.group(1), "tan": m.group(2), "rows": [], "text": h.snippet,
                                                    "amount": None, "tds": None, "deposited": None}))
        for h in src.doc.search_all(r"Total\s+for\s+TAN\s+([A-Z]{4}\d{5}[A-Z])\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})", 0):
            m = re.search(r"TAN\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)", h.text)
            for _, d in markers:
                if d["tan"] == m.group(1):
                    d["amount"], d["tds"], d["deposited"] = safe_money(m.group(2)), safe_money(m.group(3)), safe_money(m.group(4))
        rows, _, _ = extract_table(src.doc, PDF_SPEC, numeric={"amount", "tds", "deposited"},
                                   required={"section", "date", "amount", "tds"}, start_key="date",
                                   stop=r"^Total\s+for\s+TAN|^Deductor\s+\d+")
        for r in rows:
            key = (r.page_no, r.lines[0].y)
            d = None
            for pos, m in markers:
                if pos <= key:
                    d = m
            amt = safe_money(r.text("amount"))
            if amt is None:
                continue
            t = pdf_txn(r, "amount", source_kind="26as", row_index=len(res.transactions), txn_date=parse_date(r.text("date")),
                        description=f"{r.text('section')} {d['name'] if d else ''}".strip(), amount_paise=abs(amt),
                        direction="cr", tax_paise=safe_money(r.text("tds")), section=r.text("section") or None,
                        tax_id=d["tan"] if d else None, counterparty=d["name"] if d else None,
                        extra={"booking_status": r.text("status") or None,
                               "booking_date": str(parse_date(r.text("booking")) or ""),
                               "tds_deposited_paise": safe_money(r.text("deposited"))})
            res.transactions.append(t)
            if d:
                d["rows"].append(t)
        self._summaries = [m for _, m in markers]

    def _totals(self, res: ParseResult):
        for d in getattr(self, "_summaries", []):
            rows = d["rows"]
            check_equal(res, "totals_mismatch", f"deductor {d['tan']} total amount paid", d["amount"],
                        sum(t.amount_paise for t in rows))
            check_equal(res, "totals_mismatch", f"deductor {d['tan']} total tax deducted", d["tds"],
                        sum(t.tax_paise or 0 for t in rows))
        if res.transactions:
            rows_tds = sum(t.tax_paise or 0 for t in res.transactions)
            printed = res.field("total_tds")
            if printed is None:
                add_computed(res, "total_tds", rows_tds, "sum of TDS rows")
            else:
                check_equal(res, "totals_mismatch", "total tax deducted", printed.value_paise, rows_tds)
            add_computed(res, "total_amount_paid", sum(t.amount_paise for t in res.transactions), "sum of amount rows")
        if any(w.startswith("totals_mismatch") for w in res.warnings):
            res.downgrade("total_tds")

    _is168 = False


def _fy_of(d) -> str:
    s = d.year if d.month >= 4 else d.year - 1
    return f"{s}-{(s + 1) % 100:02d}"
