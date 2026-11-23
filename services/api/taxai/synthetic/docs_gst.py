"""GSTR-2B (JSON, XLSX), purchase register (XLSX), tax invoices (PDF) with planted 2B-vs-books differences."""
import json
import random
from dataclasses import replace
from datetime import date, timedelta

import openpyxl

from taxai.synthetic.pdf import LEFT, ColSpec, PdfBuilder, fmt_inr
from taxai.synthetic.scenario import Invoice, Scenario, fy_dates
from taxai.synthetic.types import WATERMARK, SyntheticFile, xlsx_bytes

STATES = {"27": "Maharashtra", "29": "Karnataka", "33": "Tamil Nadu", "24": "Gujarat", "36": "Telangana",
          "08": "Rajasthan", "23": "Madhya Pradesh", "32": "Kerala"}


def _f(p: int) -> float:
    return float(f"{p // 100}.{p % 100:02d}")


class GstSet:
    """Which invoices are in GSTR-2B vs the purchase register, with labels."""

    def __init__(self, sc: Scenario):
        rng = random.Random(f"gst:{sc.seed}:{sc.fy}")
        _, end = fy_dates(sc.fy)
        self.period = f"{end.month:02d}{end.year}"  # rtnprd e.g. 032026
        self.period_iso = f"{end.year}-{end.month:02d}"
        march = [i for i in sc.invoices if i.date.month == end.month]
        feb = [i for i in sc.invoices if i.date.month != end.month]
        self.missing_in_2b = march[:2]
        self.extra_2b = []
        for k in range(2):
            s = sc.suppliers[(k + 2) % len(sc.suppliers)]
            taxable = rng.randint(8000, 60000) * 100
            tax = taxable * 18 // 100
            same = s.state == sc.business.state
            inv = Invoice(s, f"{s.name.split()[0][:3].upper()}/X{rng.randint(100, 999)}", date(end.year, end.month, rng.randint(2, 25)),
                          taxable, 18, 0 if same else tax, tax // 2 if same else 0, tax - tax // 2 if same else 0, 0,
                          [("Consulting services", "9983", 1, taxable)])
            self.extra_2b.append(inv)
        self.period_mismatch = feb[0] if feb else None
        self.in_2b = sorted(march[2:] + self.extra_2b + ([self.period_mismatch] if self.period_mismatch else []),
                            key=lambda i: (i.supplier.gstin, i.date, i.number))
        self.taxable_mm = march[2] if len(march) > 2 else None
        self.format_variant = march[3] if len(march) > 3 else None
        self.register = []
        for inv in feb + march:
            r = inv
            if inv is self.taxable_mm:
                r = replace(inv, taxable=inv.taxable + 100000)
            if inv is self.format_variant:
                parts = inv.number.split("/")
                r = replace(inv, number=f"{parts[0]}-{parts[1]}-{int(parts[2])}")
            self.register.append((inv, r))
        self.labels = (
            [{"kind": "missing_in_2b", "invoice_number": i.number, "supplier_gstin": i.supplier.gstin} for i in self.missing_in_2b]
            + [{"kind": "missing_in_books", "invoice_number": i.number, "supplier_gstin": i.supplier.gstin} for i in self.extra_2b]
            + ([{"kind": "taxable_value_mismatch", "invoice_number": self.taxable_mm.number,
                 "supplier_gstin": self.taxable_mm.supplier.gstin, "diff_paise": 100000}] if self.taxable_mm else [])
            + ([{"kind": "invoice_number_format_variant", "invoice_number": self.format_variant.number,
                 "books_number": next(r.number for o, r in self.register if o is self.format_variant),
                 "supplier_gstin": self.format_variant.supplier.gstin}] if self.format_variant else [])
            + ([{"kind": "period_mismatch", "invoice_number": self.period_mismatch.number,
                 "supplier_gstin": self.period_mismatch.supplier.gstin, "invoice_date": self.period_mismatch.date.isoformat(),
                 "gstr2b_period": self.period_iso}] if self.period_mismatch else []))


def _inv_truth(i: Invoice, idx: int, period: str | None = None) -> dict:
    t = {"row_index": idx, "txn_date": i.date.isoformat(), "amount_paise": i.total, "direction": "dr", "tax_paise": i.tax,
         "reference": i.number, "tax_id": i.supplier.gstin, "counterparty": i.supplier.name,
         "taxable_paise": i.taxable, "igst_paise": i.igst, "cgst_paise": i.cgst, "sgst_paise": i.sgst}
    if period:
        t["tax_period"] = period
    return t


def _2b_truth(sc, g: GstSet, fmt):
    return {"doc_type": "gstr2b", "format": fmt, "labels": g.labels, "fields": {
        "gstin": sc.business.gstin, "return_period": g.period_iso,
        "total_taxable_value": sum(i.taxable for i in g.in_2b), "total_igst": sum(i.igst for i in g.in_2b),
        "total_cgst": sum(i.cgst for i in g.in_2b), "total_sgst": sum(i.sgst for i in g.in_2b)},
        "transactions": [_inv_truth(i, k, g.period_iso) for k, i in enumerate(g.in_2b)]}


def gstr2b_json(sc: Scenario, filename: str, *, corrupt_summary: bool = False) -> SyntheticFile:
    g = GstSet(sc)
    b2b = {}
    for i in g.in_2b:
        s = b2b.setdefault(i.supplier.gstin, {"ctin": i.supplier.gstin, "trdnm": i.supplier.name.upper(),
                                              "supfildt": f"11-{g.period[:2]}-{g.period[2:]}", "supprd": g.period, "inv": []})
        s["inv"].append({"inum": i.number, "typ": "R", "dt": f"{i.date:%d-%m-%Y}", "val": _f(i.total),
                         "pos": i.supplier.state if i.igst else sc.business.state, "rev": "N", "itcavl": "Y", "rsn": "",
                         "diffprcnt": 1, "srctyp": "E-invoice" if i.total > 5000000 else "",
                         "txval": _f(i.taxable), "igst": _f(i.igst), "cgst": _f(i.cgst), "sgst": _f(i.sgst), "cess": 0,
                         "items": [{"num": n + 1, "rt": i.rate, "txval": _f(q * r)} for n, (_, _, q, r) in enumerate(i.items)]})
    tot = {"txval": sum(i.taxable for i in g.in_2b), "igst": sum(i.igst for i in g.in_2b),
           "cgst": sum(i.cgst for i in g.in_2b), "sgst": sum(i.sgst for i in g.in_2b), "cess": 0}
    if corrupt_summary:
        tot["igst"] += 123400
    doc = {"_watermark": WATERMARK, "chksum": "SYNTHETIC", "data": {
        "gstin": sc.business.gstin, "rtnprd": g.period, "version": "1.0", "gendt": f"14-{(int(g.period[:2]) % 12) + 1:02d}-{g.period[2:]}",
        "docdata": {"b2b": list(b2b.values())},
        "itcsumm": {"itcavl": {"nonrevsup": {"b2b": {k: _f(v) for k, v in tot.items()}}}}}}
    return SyntheticFile(filename, json.dumps(doc, indent=1).encode(), "gstr2b", _2b_truth(sc, g, "json"))


def gstr2b_xlsx(sc: Scenario, filename: str) -> SyntheticFile:
    g = GstSet(sc)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "B2B"
    ws.append([WATERMARK])
    ws.append(["GSTR-2B - Auto-drafted ITC Statement"])
    ws.append(["GSTIN", sc.business.gstin, None, "Return Period", f"{g.period[:2]}-{g.period[2:]}"])
    ws.append([])
    ws.append(["GSTIN of supplier", "Trade/Legal name", "Invoice details", None, None, None, "Place of supply",
               "Supply Attract Reverse Charge", "Taxable Value (₹)", "Tax Amount", None, None, None,
               "GSTR-1/IFF/GSTR-5 Period", "GSTR-1/IFF/GSTR-5 Filing Date", "ITC Availability"])
    ws.append([None, None, "Invoice number", "Invoice type", "Invoice Date", "Invoice Value(₹)", None, None, None,
               "Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", "Cess(₹)", None, None, None])
    for i in g.in_2b:
        pos = i.supplier.state if i.igst else sc.business.state
        ws.append([i.supplier.gstin, i.supplier.name.upper(), i.number, "Regular", f"{i.date:%d-%m-%Y}", _f(i.total),
                   f"{pos}-{STATES.get(pos, 'State')}", "No", _f(i.taxable), _f(i.igst), _f(i.cgst), _f(i.sgst), 0,
                   f"{g.period[:2]}-{g.period[2:]}", f"11-{g.period[:2]}-{g.period[2:]}", "Yes"])
    return SyntheticFile(filename, xlsx_bytes(wb), "gstr2b", _2b_truth(sc, g, "xlsx"))


def purchase_register_xlsx(sc: Scenario, filename: str, *, corrupt_total: bool = False) -> SyntheticFile:
    g = GstSet(sc)
    rng = random.Random(f"pr:{sc.seed}:{sc.fy}")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Purchase Register"
    start, end = fy_dates(sc.fy)
    ws.append([WATERMARK])
    ws.append([sc.business.name, None, None, f"GSTIN: {sc.business.gstin}"])
    ws.append(["Purchase Register", None, None, f"{date(end.year, 2, 1):%d-%b-%Y} to {end:%d-%b-%Y}"])
    ws.append([])
    ws.append(["Date", "Voucher No", "Supplier Name", "Supplier GSTIN", "Invoice No", "Invoice Date", "Taxable Value",
               "IGST", "CGST", "SGST", "Cess", "Invoice Value"])
    rows = []
    for k, (_, r) in enumerate(g.register, start=1):
        vdate = r.date + timedelta(days=rng.randint(0, 2))
        if vdate > end:
            vdate = end
        tax = r.igst + r.cgst + r.sgst
        ws.append([vdate, f"PUR/{k:04d}", r.supplier.name, r.supplier.gstin, r.number, r.date, _f(r.taxable),
                   _f(r.igst) or None, _f(r.cgst) or None, _f(r.sgst) or None, None, _f(r.taxable + tax)])
        rows.append(r)
    tt = sum(r.taxable for r in rows)
    ws.append([None, None, "Total", None, None, None, _f(tt + (100000 if corrupt_total else 0)),
               _f(sum(r.igst for r in rows)), _f(sum(r.cgst for r in rows)), _f(sum(r.sgst for r in rows)), None,
               _f(sum(r.taxable + r.igst + r.cgst + r.sgst for r in rows))])
    txns = []
    for k, r in enumerate(rows):
        t = {"row_index": k, "txn_date": r.date.isoformat(), "amount_paise": r.taxable + r.igst + r.cgst + r.sgst,
             "direction": "dr", "tax_paise": r.igst + r.cgst + r.sgst, "reference": r.number, "tax_id": r.supplier.gstin,
             "counterparty": r.supplier.name, "taxable_paise": r.taxable}
        txns.append(t)
    truth = {"doc_type": "purchase_register", "format": "xlsx", "labels": g.labels, "fields": {
        "entity_name": sc.business.name, "gstin": sc.business.gstin, "total_taxable_value": tt,
        "total_invoice_value": sum(t["amount_paise"] for t in txns)}, "transactions": txns}
    return SyntheticFile(filename, xlsx_bytes(wb), "purchase_register", truth)


def invoice_pdf(sc: Scenario, inv: Invoice, filename: str) -> SyntheticFile:
    b = PdfBuilder(title=f"Tax Invoice {inv.number}", author=inv.supplier.name)
    b.new_page()
    b.heading("TAX INVOICE")
    b.line(inv.supplier.name, bold=True, size=11)
    b.line(f"Unit 7, Synthetic Industrial Estate, {inv.supplier.city}, {STATES.get(inv.supplier.state, '')}")
    b.kv([("Supplier GSTIN", inv.supplier.gstin), ("Invoice No", inv.number), ("Invoice Date", f"{inv.date:%d/%m/%Y}"),
          ("Place of Supply", f"{sc.business.state}-{STATES.get(sc.business.state, '')}"),
          ("Bill To", sc.business.name), ("Buyer GSTIN", sc.business.gstin)], x_value=160)
    b.nl(6)
    cols = [ColSpec("Sr", LEFT, 58), ColSpec("Description of Goods", 62, 250), ColSpec("HSN", 255, 300),
            ColSpec("Qty", 305, 340, "right"), ColSpec("Rate", 350, 440, "right"), ColSpec("Amount", 450, 555, "right")]
    b.table(cols, [[str(n), d, h, str(q), fmt_inr(r), fmt_inr(q * r)] for n, (d, h, q, r) in enumerate(inv.items, start=1)])
    pairs = [("Taxable Value", fmt_inr(inv.taxable))]
    if inv.igst:
        pairs.append((f"IGST @ {inv.rate}%", fmt_inr(inv.igst)))
    else:
        pairs += [(f"CGST @ {inv.rate // 2}%", fmt_inr(inv.cgst)), (f"SGST @ {inv.rate // 2}%", fmt_inr(inv.sgst))]
    pairs.append(("Total Invoice Value", fmt_inr(inv.total)))
    b.kv(pairs, x_label=330, x_value=460)
    b.nl(8)
    b.line("Declaration: synthetic test invoice. Not valid for input tax credit.", size=7)
    truth = {"doc_type": "invoice", "format": "pdf", "fields": {
        "supplier_name": inv.supplier.name, "supplier_gstin": inv.supplier.gstin, "buyer_name": sc.business.name,
        "buyer_gstin": sc.business.gstin, "invoice_number": inv.number, "invoice_date": inv.date.isoformat(),
        "taxable_value": inv.taxable, "igst": inv.igst, "cgst": inv.cgst, "sgst": inv.sgst, "total_amount": inv.total},
        "transactions": [_inv_truth(inv, 0)]}
    return SyntheticFile(filename, b.finish(), "invoice", truth)
