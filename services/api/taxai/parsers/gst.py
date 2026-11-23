"""GSTR-2B (JSON / XLSX), purchase & sales registers (XLSX / CSV), tax invoices (PDF)  -- F-028 parse side.

Every invoice row carries the tax period explicitly (`extra.tax_period`, YYYY-MM) plus taxable value and the
IGST/CGST/SGST/cess split in paise, so matching can report match type, unmatched entries and period mismatches.
Checks: invoice value = taxable + taxes; GSTR-2B ITC summary = sum of invoices; register total row = sum of rows."""
import re

from taxai.parsers.base import CONF_EXACT, FieldOut, ParseResult, TxnOut
from taxai.parsers.common import (AMT, GSTIN_RE, Parser, check_equal, find_table, iter_rows, pdf_txn, safe_money, tab_txn)
from taxai.parsers.layout import extract_table
from taxai.parsers.money import parse_date
from taxai.parsers.source import Source, add_computed, json_field, pdf_field
from taxai.parsers.tabular import Sheet, find_header


def period_iso(rtnprd: str | None) -> str | None:
    """'032026' / '03-2026' / 'Mar-2026' -> '2026-03'."""
    if not rtnprd:
        return None
    s = str(rtnprd).strip()
    if m := re.fullmatch(r"(\d{2})[-/]?(\d{4})", s):
        return f"{m.group(2)}-{m.group(1)}"
    d = parse_date(f"01-{s}") if re.fullmatch(r"[A-Za-z]{3,9}[- ]\d{4}", s) else None
    return f"{d.year}-{d.month:02d}" if d else None


def _check_value(res: ParseResult, t: TxnOut):
    x = t.extra
    taxable = x.get("taxable_paise")
    if taxable is None:
        return
    tax = sum(x.get(k) or 0 for k in ("igst_paise", "cgst_paise", "sgst_paise", "cess_paise"))
    t.tax_paise = tax
    if taxable + tax != t.amount_paise:
        res.warn("invoice_value_mismatch", f"invoice {t.reference}: value {t.amount_paise / 100:.2f} != taxable + tax "
                                           f"{(taxable + tax) / 100:.2f}")


class GSTR2BParser(Parser):
    doc_type = "gstr2b"
    formats = ("json", "xlsx", "csv")
    source_kind = "gstr2b"
    keywords = [(r"GSTR-?\s*2B", 0.7), (r"rtnprd|itcsumm|\"ctin\"", 0.6), (r"\"docdata\"", 0.3), (r"auto-?drafted\s+ITC", 0.3),
                (r"GSTIN\s+of\s+supplier", 0.25)]
    expected = {"gstin": True, "return_period": True}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        if src.kind == "json":
            self._json(src, res)
        else:
            self._xlsx(src, res)
        for t in res.transactions:
            _check_value(res, t)
        rp = res.value("return_period")
        for t in res.transactions:
            t.extra["tax_period"] = rp
            t.extra["invoice_period"] = f"{t.txn_date:%Y-%m}" if t.txn_date else None
        tot = {k: sum(t.extra.get(f"{k}_paise") or 0 for t in res.transactions) for k in ("taxable", "igst", "cgst", "sgst")}
        for k, v in tot.items():
            key = "total_taxable_value" if k == "taxable" else f"total_{k}"
            if res.field(key):
                check_equal(res, "summary_mismatch", f"ITC summary {k}", res.value(key), v, (key,))
            elif res.transactions:
                add_computed(res, key, v, f"sum of {len(res.transactions)} invoices")
        return self.finalize(res)

    def _json(self, src: Source, res: ParseResult):
        d = src.json
        data = d.get("data", d)
        json_field(res, "gstin", data.get("gstin"), "$.data.gstin", "id")
        rp = period_iso(data.get("rtnprd"))
        if rp:
            res.fields.append(FieldOut("return_period", "text", value_text=rp, confidence=CONF_EXACT,
                                       snippet=f"[$.data.rtnprd] {data.get('rtnprd')}"))
        docdata = data.get("docdata") or {}
        for sec, key, direction in (("b2b", "inv", "dr"), ("b2ba", "inv", "dr"), ("cdnr", "nt", "cr")):
            for si, sup in enumerate(docdata.get(sec) or []):
                for ii, inv in enumerate(sup.get(key) or []):
                    path = f"$.data.docdata.{sec}[{si}].{key}[{ii}]"
                    num = inv.get("inum") or inv.get("ntnum")
                    res.transactions.append(TxnOut(
                        source_kind="gstr2b", row_index=len(res.transactions), txn_date=parse_date(inv.get("dt")),
                        description=f"{sec.upper()} {num} {sup.get('trdnm', '')}".strip(),
                        amount_paise=abs(safe_money(inv.get("val")) or 0), direction=direction, reference=num,
                        tax_id=(sup.get("ctin") or "").upper() or None, counterparty=sup.get("trdnm"),
                        snippet=f"[{path}] {sup.get('ctin')} {num} {inv.get('dt')} {inv.get('val')}"[:300],
                        extra={"section": sec, "taxable_paise": safe_money(inv.get("txval")),
                               "igst_paise": safe_money(inv.get("igst")) or 0, "cgst_paise": safe_money(inv.get("cgst")) or 0,
                               "sgst_paise": safe_money(inv.get("sgst")) or 0, "cess_paise": safe_money(inv.get("cess")) or 0,
                               "place_of_supply": inv.get("pos"), "reverse_charge": inv.get("rev"),
                               "itc_available": inv.get("itcavl"), "invoice_type": inv.get("typ"),
                               "supplier_period": period_iso(sup.get("supprd")), "source_ref": {"path": path}}))
        summ = (((data.get("itcsumm") or {}).get("itcavl") or {}).get("nonrevsup") or {}).get("b2b") or {}
        for k, key in (("txval", "total_taxable_value"), ("igst", "total_igst"), ("cgst", "total_cgst"), ("sgst", "total_sgst")):
            if k in summ:
                json_field(res, key, summ[k], f"$.data.itcsumm.itcavl.nonrevsup.b2b.{k}", "money")

    SPEC = {"gstin": ["GSTIN of supplier"], "name": ["Trade/Legal name"], "inum": ["Invoice number"],
            "type": ["Invoice type"], "date": ["Invoice Date"], "value": ["Invoice Value(₹)", "Invoice Value"],
            "pos": ["Place of supply"], "rev": ["Supply Attract Reverse Charge"], "taxable": ["Taxable Value (₹)", "Taxable Value"],
            "igst": ["Integrated Tax(₹)", "Integrated Tax"], "cgst": ["Central Tax(₹)", "Central Tax"],
            "sgst": ["State/UT Tax(₹)", "State/UT Tax"], "cess": ["Cess(₹)", "Cess"], "period": ["GSTR-1/IFF/GSTR-5 Period"],
            "itc": ["ITC Availability"]}

    def _xlsx(self, src: Source, res: ParseResult):
        for sh in src.sheets:
            # the portal workbook uses two header rows; merge each pair before matching
            for r in range(min(len(sh.rows) - 1, 40)):
                a, b = sh.rows[r], sh.rows[r + 1]
                merged = [(b[i] if i < len(b) and b[i] not in (None, "") else (a[i] if i < len(a) else None))
                          for i in range(max(len(a), len(b)))]
                h = find_header(Sheet(sh.name, [merged]), self.SPEC, {"gstin", "inum", "taxable"})
                if h:
                    self._xlsx_rows(sh, r + 1, h[1], res)
                    return
        res.warn("no_table", "GSTR-2B B2B header not found")

    def _xlsx_rows(self, sh: Sheet, hr: int, cm: dict, res: ParseResult):
        for r in range(0, hr):
            row = sh.rows[r]
            for c, v in enumerate(row):
                if isinstance(v, str) and v.strip().upper() == "GSTIN" and c + 1 < len(row) and row[c + 1]:
                    from taxai.parsers.source import cell_field
                    f = cell_field("gstin", "id", sh, r, c + 1)
                    if f:
                        res.fields.append(f)
                if isinstance(v, str) and v.strip().lower() == "return period" and c + 1 < len(row):
                    rp = period_iso(row[c + 1])
                    if rp:
                        res.fields.append(FieldOut("return_period", "text", value_text=rp, confidence=CONF_EXACT,
                                                   snippet=f"[{sh.ref(r, c + 1)}] {sh.row_text(r)}"))
        for row in iter_rows(sh, hr, cm):
            if not GSTIN_RE.fullmatch(row.text("gstin").upper()):
                continue
            res.transactions.append(tab_txn(
                row, source_kind="gstr2b", row_index=len(res.transactions), txn_date=parse_date(row.get("date")),
                description=f"B2B {row.text('inum')} {row.text('name')}", amount_paise=abs(safe_money(row.get("value")) or 0),
                direction="dr", reference=row.text("inum"), tax_id=row.text("gstin").upper(), counterparty=row.text("name"),
                extra={"section": "b2b", "taxable_paise": safe_money(row.get("taxable")),
                       "igst_paise": safe_money(row.get("igst")) or 0, "cgst_paise": safe_money(row.get("cgst")) or 0,
                       "sgst_paise": safe_money(row.get("sgst")) or 0, "cess_paise": safe_money(row.get("cess")) or 0,
                       "place_of_supply": row.text("pos") or None, "reverse_charge": row.text("rev") or None,
                       "itc_available": row.text("itc") or None, "supplier_period": period_iso(row.text("period"))}))


class RegisterParser(Parser):
    """Purchase register (default) or sales register (title says so)."""
    doc_type = "purchase_register"
    formats = ("xlsx", "csv")
    source_kind = "purchase"
    keywords = [(r"purchase\s+register|purchase\s+book|inward\s+supplies", 0.75), (r"supplier\s+gstin", 0.2),
                (r"taxable\s+value", 0.1), (r"invoice\s+no", 0.05)]
    expected = {"total_taxable_value": True}
    SPEC = {"vdate": ["Date", "Voucher Date"], "vno": ["Voucher No", "Vch No", "Voucher No."],
            "name": ["Supplier Name", "Party Name", "Customer Name", "Party"],
            "gstin": ["Supplier GSTIN", "GSTIN", "GSTIN/UIN", "Customer GSTIN", "Party GSTIN"],
            "inum": ["Invoice No", "Invoice No.", "Invoice Number", "Bill No", "Supplier Invoice No"],
            "idate": ["Invoice Date", "Bill Date"], "taxable": ["Taxable Value", "Taxable Amount", "Assessable Value"],
            "igst": ["IGST", "Integrated Tax"], "cgst": ["CGST", "Central Tax"], "sgst": ["SGST", "SGST/UTGST", "State Tax"],
            "cess": ["Cess"], "value": ["Invoice Value", "Total", "Gross Total", "Total Amount"]}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        sales = bool(re.search(r"sales\s+register|sales\s+book|outward\s+supplies", src.text[:5000], re.I))
        if sales:
            res.doc_type = "sales_register"
        kind, direction = ("sales", "cr") if sales else ("purchase", "dr")
        t = find_table(src, self.SPEC, {"inum", "taxable"})
        if not t:
            res.warn("no_table", "register header not found")
            return self.finalize(res)
        sh, hr, cm = t
        for r in range(hr):
            for c, v in enumerate(sh.rows[r]):
                if isinstance(v, str) and (m := re.search(r"GSTIN\s*:?\s*(" + GSTIN_RE.pattern[2:-2] + ")", v)):
                    from taxai.parsers.source import cell_field
                    f = cell_field("gstin", "id", sh, r, c)
                    if f:
                        f.value_text = m.group(1)
                        res.fields.append(f)
                    nm = cell_field("entity_name", "text", sh, r, 0)
                    if nm and not res.field("entity_name"):
                        res.fields.append(nm)
        total_row = None
        for row in iter_rows(sh, hr, cm, stop_on_blank=False):
            label = " ".join(str(v) for v in sh.rows[row.r] if isinstance(v, str)).strip().lower()
            if not row.text("inum") and re.match(r"(grand\s+)?total", label):
                total_row = row
                continue
            if not row.text("inum"):
                continue
            taxable = safe_money(row.get("taxable"))
            igst, cgst, sgst, cess = (safe_money(row.get(k)) or 0 for k in ("igst", "cgst", "sgst", "cess"))
            value = safe_money(row.get("value"))
            if value is None and taxable is not None:
                value = taxable + igst + cgst + sgst + cess
            d = parse_date(row.get("idate")) or parse_date(row.get("vdate"))
            res.transactions.append(tab_txn(
                row, source_kind=kind, row_index=len(res.transactions), txn_date=d,
                description=f"{row.text('inum')} {row.text('name')}".strip(), amount_paise=abs(value or 0), direction=direction,
                reference=row.text("inum"), tax_id=row.text("gstin").upper() or None, counterparty=row.text("name") or None,
                extra={"taxable_paise": taxable, "igst_paise": igst, "cgst_paise": cgst, "sgst_paise": sgst, "cess_paise": cess,
                       "voucher_no": row.text("vno") or None,
                       "voucher_date": str(parse_date(row.get("vdate")) or "") or None,
                       "tax_period": f"{d:%Y-%m}" if d else None}))
        for tx in res.transactions:
            _check_value(res, tx)
        rows_tt = sum(tx.extra.get("taxable_paise") or 0 for tx in res.transactions)
        rows_val = sum(tx.amount_paise for tx in res.transactions)
        if total_row is not None:
            from taxai.parsers.source import cell_field
            f = cell_field("total_taxable_value", "money", sh, total_row.r, cm["taxable"])
            if f:
                res.fields.append(f)
                check_equal(res, "totals_mismatch", "register total taxable value", f.value_paise, rows_tt, ("total_taxable_value",))
            if "value" in cm:
                f2 = cell_field("total_invoice_value", "money", sh, total_row.r, cm["value"])
                if f2:
                    res.fields.append(f2)
                    check_equal(res, "totals_mismatch", "register total invoice value", f2.value_paise, rows_val,
                                ("total_invoice_value",))
        elif res.transactions:
            add_computed(res, "total_taxable_value", rows_tt, "sum of rows (no total row printed)")
            add_computed(res, "total_invoice_value", rows_val, "sum of rows (no total row printed)")
        return self.finalize(res)


class InvoiceParser(Parser):
    doc_type = "invoice"
    formats = ("pdf", "image")
    source_kind = "invoice"
    keywords = [(r"tax\s+invoice|\binvoice\b", 0.45), (r"\bHSN\b|SAC", 0.2), (r"place\s+of\s+supply", 0.2),
                (r"GSTIN", 0.1), (r"[CSI]GST\s*@", 0.15)]
    expected = {"supplier_gstin": True, "invoice_number": True, "invoice_date": True, "taxable_value": True,
                "total_amount": True}
    SPEC = {"sr": ["Sr", "Sr No", "S.No"], "desc": ["Description of Goods", "Description", "Particulars", "Item"],
            "hsn": ["HSN", "HSN/SAC", "SAC"], "qty": ["Qty", "Quantity"], "rate": ["Rate"], "amount": ["Amount", "Taxable Value"]}

    def parse(self, src: Source) -> ParseResult:
        res = self.result()
        first = next((ln for ln in src.doc.lines if "SYNTHETIC SAMPLE" not in ln.text.upper()
                      and not re.search(r"tax\s+invoice", ln.text, re.I)), None)
        if first:
            from taxai.parsers.source import _typed
            f = _typed("supplier_name", "text", first.text, False, 0.9, page_no=first.page_no, bbox=first.bbox,
                       snippet=first.text)
            if f:
                res.fields.append(f)
        pdf_field(res, src, "supplier_gstin", r"Supplier\s+GSTIN\s*:?\s*" + GSTIN_RE.pattern, "id")
        if not res.field("supplier_gstin"):
            pdf_field(res, src, "supplier_gstin", GSTIN_RE.pattern, "id")
        pdf_field(res, src, "buyer_gstin", r"(?:Buyer|Recipient|Customer)\s+GSTIN\s*:?\s*" + GSTIN_RE.pattern, "id")
        pdf_field(res, src, "buyer_name", r"(?:Bill\s+To|Buyer)\s*:?\s*(.+)$")
        pdf_field(res, src, "invoice_number", r"Invoice\s+(?:No\.?|Number)\s*:?\s*(\S+)", "id")
        pdf_field(res, src, "invoice_date", r"Invoice\s+Date\s*:?\s*(\S+)", "date")
        pdf_field(res, src, "place_of_supply", r"Place\s+of\s+Supply\s*:?\s*(.+)$")
        pdf_field(res, src, "taxable_value", r"Taxable\s+Value\s*:?\s*" + AMT + r"\s*$", "money")
        pdf_field(res, src, "igst", r"IGST\s*(?:@\s*[\d.]+%)?\s*:?\s*" + AMT + r"\s*$", "money")
        pdf_field(res, src, "cgst", r"CGST\s*(?:@\s*[\d.]+%)?\s*:?\s*" + AMT + r"\s*$", "money")
        pdf_field(res, src, "sgst", r"(?:SGST|UTGST)\s*(?:@\s*[\d.]+%)?\s*:?\s*" + AMT + r"\s*$", "money")
        pdf_field(res, src, "total_amount", r"(?:Total\s+Invoice\s+Value|Grand\s+Total|Invoice\s+Total)\s*:?\s*" + AMT + r"\s*$", "money")
        rows, _, _ = extract_table(src.doc, self.SPEC, numeric={"rate", "amount"}, required={"desc", "amount"},
                                   start_key="sr", is_start=lambda s: s.strip().isdigit(), continuation_keys={"desc"},
                                   stop=r"^Taxable\s+Value")
        items = [safe_money(r.text("amount")) or 0 for r in rows]
        taxable = res.value("taxable_value")
        if rows:
            check_equal(res, "totals_mismatch", "taxable value vs line items", taxable, sum(items), ("taxable_value",))
        tax = sum(res.value(k) or 0 for k in ("igst", "cgst", "sgst"))
        total = res.value("total_amount")
        if taxable is not None and total is not None:
            check_equal(res, "totals_mismatch", "invoice total vs taxable + tax", total, taxable + tax, ("total_amount",))
        for k in ("igst", "cgst", "sgst"):
            if not res.field(k) and taxable is not None:
                res.fields.append(FieldOut(k, "money", value_paise=0, confidence=CONF_EXACT,
                                           snippet="computed: tax not charged on this invoice", extractor="computed"))
        if total is not None:
            f = res.field("total_amount")
            d = res.value("invoice_date")
            res.transactions.append(TxnOut(
                source_kind="invoice", row_index=0, txn_date=d, description=f"Invoice {res.value('invoice_number') or ''}".strip(),
                amount_paise=abs(total), direction="dr", reference=res.value("invoice_number"),
                tax_id=res.value("supplier_gstin"), counterparty=res.value("supplier_name"), tax_paise=tax,
                page_no=f.page_no, bbox=f.bbox, snippet=f.snippet,
                extra={"taxable_paise": taxable, "igst_paise": res.value("igst") or 0, "cgst_paise": res.value("cgst") or 0,
                       "sgst_paise": res.value("sgst") or 0, "tax_period": f"{d:%Y-%m}" if d else None,
                       "line_items": len(rows)}))
        _ = pdf_txn
        return self.finalize(res)
