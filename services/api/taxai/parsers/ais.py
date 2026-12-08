"""AIS (Annual Information Statement) and TIS (Taxpayer Information Summary) imports (F-020).

AIS: JSON (portal-style download), CSV (utility export) and summary PDF. Every information line becomes an
`ais` transaction; category totals and the summary block are reconciled against the detail rows, and any
difference raises a warning (`summary_mismatch` / `totals_mismatch`). The summary PDF yields
`summary.<information code>` fields that the pipeline cross-checks against a detail import in the same
engagement. TIS: PDF / CSV category rows -> `tis` transactions (derived value; processed/accepted in extra)."""
import re
from collections import OrderedDict

from taxai.parsers.base import CONF_EXACT, FieldOut, ParseResult, TxnOut
from taxai.parsers.common import (Parser, TAN_RE, check_equal, find_table, iter_rows, pdf_txn, safe_money, tab_txn)
from taxai.parsers.layout import extract_table
from taxai.parsers.money import parse_date
from taxai.parsers.source import Source, json_field, pdf_field, tab_field

AIS_CSV_SPEC = {"code": ["Information Code"], "desc": ["Information Description"], "source": ["Information Source"],
                "quarter": ["Quarter"], "date": ["Date of Payment/Credit", "Date"], "amount": ["Amount Paid/Credited", "Amount"],
                "tds": ["TDS Deducted", "Tax Deducted"], "deposited": ["TDS Deposited"], "status": ["Status"]}
SUMMARY_SPEC = {"code": ["Information Code"], "desc": ["Information Description", "Description"], "count": ["Count"],
                "amount": ["Amount"]}
SUMMARY_PDF_SPEC = {"sr": ["Sr", "Sr No"], "code": ["Information Code"], "desc": ["Information Description"],
                    "source": ["Information Source"], "count": ["Count"], "amount": ["Amount"]}
CODE_RE = re.compile(r"^(?:TDS|TCS|SFT|EMP|BUS|OTH|GST|DIV|INT)[-\w().]*$", re.I)


def split_source(src: str) -> tuple[str, str | None]:
    """'NAME (TAN)' -> (NAME, TAN)."""
    m = re.match(r"^(.*?)\s*\(([A-Z]{4}\d{5}[A-Z]|[A-Z]{5}\d{4}[A-Z])\)\s*$", src or "")
    return (m.group(1).strip(), m.group(2)) if m else ((src or "").strip(), None)


class AISParser(Parser):
    doc_type = "ais"
    formats = ("json", "csv", "xlsx", "pdf", "image")
    source_kind = "ais"
    keywords = [(r"annual\s+information\s+statement", 0.7), (r"\bAIS\b", 0.25), (r"information\s+code|informationCode", 0.25),
                (r"tdsTcsInformation|sftInformation", 0.4), (r"information\s+source", 0.1)]
    expected = {"pan": True, "financial_year": True}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        if src.kind == "json":
            self._json(src, res)
        elif src.is_tabular:
            self._csv(src, res)
        else:
            self._pdf(src, res)
        return self.finalize(res)

    def _period_fields(self, res, getter):
        pass

    # ------------------------------------------------------------ JSON
    def _json(self, src: Source, res: ParseResult):
        d = src.json
        json_field(res, "pan", d.get("pan"), "$.pan", "id")
        json_field(res, "assessee_name", d.get("name"), "$.name")
        json_field(res, "financial_year", d.get("financialYear"), "$.financialYear", "year")
        json_field(res, "assessment_year", d.get("assessmentYear"), "$.assessmentYear", "year")
        by_code: OrderedDict = OrderedDict()
        for part in ("tdsTcsInformation", "sftInformation", "otherInformation"):
            for gi, g in enumerate(d.get(part) or []):
                code = g.get("informationCode")
                name, tid = split_source(g.get("informationSource", ""))
                rows = []
                for ri, r in enumerate(g.get("details") or []):
                    amt = safe_money(r.get("amountPaidCredited", r.get("amount")))
                    if amt is None:
                        res.warn("row_unparsed", f"$.{part}[{gi}].details[{ri}] has no amount")
                        continue
                    path = f"$.{part}[{gi}].details[{ri}]"
                    t = TxnOut(source_kind="ais", row_index=len(res.transactions),
                               txn_date=parse_date(r.get("dateOfPaymentCredit") or r.get("date")),
                               description=f"{code} {g.get('informationDescription', '')}".strip(), amount_paise=abs(amt),
                               direction="cr", tax_paise=safe_money(r.get("tdsDeducted")), section=code, tax_id=tid,
                               counterparty=name, snippet=f"[{path}] {code} {name} {r.get('dateOfPaymentCredit', '')} "
                                                          f"{r.get('amountPaidCredited', r.get('amount'))}"[:300],
                               extra={"quarter": r.get("quarter"), "status": r.get("status"),
                                      "information_description": g.get("informationDescription"),
                                      "tds_deposited_paise": safe_money(r.get("tdsDeposited")),
                                      "source_ref": {"path": path}})
                    res.transactions.append(t)
                    rows.append(t)
                check_equal(res, "totals_mismatch", f"{code} from {name}: category amount",
                            safe_money(g.get("amount")), sum(t.amount_paise for t in rows))
                if g.get("count") is not None and int(g["count"]) != len(rows):
                    res.warn("totals_mismatch", f"{code} from {name}: count {g['count']} but {len(rows)} rows")
                by_code[code] = by_code.get(code, 0) + sum(t.amount_paise for t in rows)
        summary = d.get("summary") or []
        if isinstance(summary, dict):
            summary = summary.get("totals") or []
        for si, s in enumerate(summary):
            code = s.get("informationCode")
            f = json_field(res, f"summary.{code}", s.get("amount"), f"$.summary[{si}].amount", "money")
            if f is not None:
                ok = check_equal(res, "summary_mismatch", f"summary for {code} vs detail rows", f.value_paise, by_code.get(code, 0))
                if not ok:
                    f.confidence = 0.6
        for code in by_code:
            if summary and not res.field(f"summary.{code}"):
                res.warn("summary_mismatch", f"{code} has detail rows but no summary line")

    # ------------------------------------------------------------ CSV / XLSX
    def _csv(self, src: Source, res: ParseResult):
        t = find_table(src, AIS_CSV_SPEC, {"code", "amount", "date"})
        if not t:
            res.warn("no_table", "AIS detail header not found")
            return
        sh, hr, cm = t
        tab_field(res, sh, "pan", ["PAN"], "id", max_rows=hr)
        tab_field(res, sh, "assessee_name", ["Name"], max_rows=hr)
        tab_field(res, sh, "financial_year", ["Financial Year"], "year", max_rows=hr)
        tab_field(res, sh, "assessment_year", ["Assessment Year"], "year", max_rows=hr)
        by_code: OrderedDict = OrderedDict()
        last = hr
        for row in iter_rows(sh, hr, cm):
            last = row.r
            amt = safe_money(row.get("amount"))
            if amt is None:
                continue
            code = row.text("code")
            name, tid = split_source(row.text("source"))
            res.transactions.append(tab_txn(row, source_kind="ais", row_index=len(res.transactions),
                                            txn_date=parse_date(row.get("date")), description=f"{code} {row.text('desc')}",
                                            amount_paise=abs(amt), direction="cr", tax_paise=safe_money(row.get("tds")),
                                            section=code, tax_id=tid, counterparty=name,
                                            extra={"quarter": row.text("quarter") or None, "status": row.text("status") or None,
                                                   "information_description": row.text("desc"),
                                                   "tds_deposited_paise": safe_money(row.get("deposited"))}))
            by_code[code] = by_code.get(code, 0) + abs(amt)
        from taxai.parsers.tabular import Sheet, find_header
        rest = Sheet(sh.name, sh.rows)
        h = find_header(Sheet(sh.name, [[] for _ in range(last + 1)] + sh.rows[last + 1:]), SUMMARY_SPEC,
                        {"code", "amount"}, max_scan=len(sh.rows))
        if h:
            srow, scm = h
            for row in iter_rows(rest, srow, scm):
                code = row.text("code")
                from taxai.parsers.source import cell_field
                f = cell_field(f"summary.{code}", "money", rest, row.r, scm["amount"])
                if f is None:
                    continue
                res.fields.append(f)
                if not check_equal(res, "summary_mismatch", f"summary for {code} vs detail rows", f.value_paise,
                                   by_code.get(code, 0)):
                    f.confidence = 0.6

    # ------------------------------------------------------------ summary PDF
    def _pdf(self, src: Source, res: ParseResult):
        pdf_field(res, src, "pan", r"^PAN\s*:?\s*([A-Z]{5}\d{4}[A-Z])", "id")
        pdf_field(res, src, "assessee_name", r"^Name\s*:?\s*(.+)$")
        pdf_field(res, src, "financial_year", r"Financial\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
        pdf_field(res, src, "assessment_year", r"Assessment\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
        rows, _, _ = extract_table(src.doc, SUMMARY_PDF_SPEC, numeric={"amount"}, required={"code", "amount"},
                                   start_key="code", is_start=lambda s: bool(CODE_RE.match(s.split()[0] if s else "")),
                                   continuation_keys={"desc", "source"})
        agg: OrderedDict = OrderedDict()
        for r in rows:
            amt = safe_money(r.text("amount"))
            if amt is None:
                continue
            code = r.text("code")
            a = agg.setdefault(code, {"amount": 0, "rows": []})
            a["amount"] += amt
            a["rows"].append(r)
        from taxai.parsers.base import union_bbox
        for code, a in agg.items():
            first = a["rows"][0]
            same_page = all(r.page_no == first.page_no for r in a["rows"])
            res.fields.append(FieldOut(
                f"summary.{code}", "money", value_text=" + ".join(r.text("amount") for r in a["rows"]),
                value_paise=a["amount"], confidence=0.97, page_no=first.page_no,
                bbox=union_bbox([r.bbox("amount") for r in a["rows"]]) if same_page else first.bbox("amount"),
                snippet=" | ".join(r.snippet for r in a["rows"])[:300]))
        res.warn("summary_only", "AIS summary has category totals only; detail rows come from the AIS JSON/CSV")


# TIS category -> code carried in `section`, so tis_vs_ais can total AIS detail rows by the same category
# (the rule pack maps AIS information codes onto these codes). First match wins; unknown categories get none.
TIS_CODES = [(r"salary", "TIS-SALARY"), (r"interest.*saving", "TIS-INT-SB"),
             (r"interest.*(?:deposit|\bfd\b|term)", "TIS-INT-DEP"), (r"interest", "TIS-INT-OTHER"),
             (r"dividend", "TIS-DIVIDEND"), (r"professional|technical", "TIS-PROF-RECEIPTS"),
             (r"securities|mutual\s+fund|shares", "TIS-SEC-SALE"), (r"rent", "TIS-RENT"),
             (r"business|contract", "TIS-BUS-RECEIPTS")]


def tis_code(category: str) -> str | None:
    return next((c for rx, c in TIS_CODES if re.search(rx, category or "", re.I)), None)


TIS_SPEC = {"sr": ["Sr No", "Sr. No.", "Sr"], "category": ["Information Category", "Category"],
            "processed": ["Processed Value"], "accepted": ["Accepted Value", "Accepted by Taxpayer"],
            "derived": ["Derived Value"]}


class TISParser(Parser):
    doc_type = "tis"
    formats = ("pdf", "image", "csv", "xlsx")
    source_kind = "tis"
    keywords = [(r"taxpayer\s+information\s+summary", 0.75), (r"\bTIS\b", 0.25), (r"derived\s+value", 0.25),
                (r"processed\s+value", 0.15)]
    expected = {"pan": True, "financial_year": True}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        if src.is_tabular:
            t = find_table(src, TIS_SPEC, {"category", "derived"})
            if not t:
                res.warn("no_table", "TIS header not found")
                return self.finalize(res)
            sh, hr, cm = t
            tab_field(res, sh, "pan", ["PAN"], "id", max_rows=hr)
            tab_field(res, sh, "assessee_name", ["Name"], max_rows=hr)
            tab_field(res, sh, "financial_year", ["Financial Year"], "year", max_rows=hr)
            tab_field(res, sh, "assessment_year", ["Assessment Year"], "year", max_rows=hr)
            for row in iter_rows(sh, hr, cm):
                der = safe_money(row.get("derived"))
                if der is None:
                    continue
                res.transactions.append(tab_txn(row, source_kind="tis", row_index=len(res.transactions), txn_date=None,
                                                description=row.text("category"), amount_paise=abs(der), direction="cr",
                                                section=tis_code(row.text("category")),
                                                extra={"processed_paise": safe_money(row.get("processed")),
                                                       "accepted_paise": safe_money(row.get("accepted"))}))
        else:
            pdf_field(res, src, "pan", r"^PAN\s*:?\s*([A-Z]{5}\d{4}[A-Z])", "id")
            pdf_field(res, src, "assessee_name", r"^Name\s*:?\s*(.+)$")
            pdf_field(res, src, "financial_year", r"Financial\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
            pdf_field(res, src, "assessment_year", r"Assessment\s+Year\s*:?\s*(20\d{2}\s*-\s*\d{2,4})", "year")
            rows, _, _ = extract_table(src.doc, TIS_SPEC, numeric={"processed", "accepted", "derived"},
                                       required={"category", "derived"}, start_key="sr", is_start=lambda s: s.strip().isdigit(),
                                       continuation_keys={"category"})
            for r in rows:
                der = safe_money(r.text("derived"))
                if der is None:
                    continue
                res.transactions.append(pdf_txn(r, "derived", source_kind="tis", row_index=len(res.transactions),
                                                txn_date=None, description=r.text("category"), amount_paise=abs(der),
                                                direction="cr", section=tis_code(r.text("category")), extra={"processed_paise": safe_money(r.text("processed")),
                                                                       "accepted_paise": safe_money(r.text("accepted"))}))
        for t in res.transactions:
            p = t.extra.get("processed_paise")
            if p is not None and p != t.amount_paise:
                t.extra["modified_by_feedback"] = True
        return self.finalize(res)


_ = (TAN_RE, CONF_EXACT)
