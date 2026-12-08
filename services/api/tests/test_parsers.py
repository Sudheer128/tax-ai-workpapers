"""DOCAI-A parsers: Indian numbers/dates, truth recovery per type and format (exact paise), provenance, totals
reconciliation (F-015), year-sensitive Form 26AS / 168 (F-021), AIS/TIS totals (F-020), GSTR-2B (F-028), detection."""
import copy
import json
from datetime import date

import pytest

from taxai.parsers import registry
from taxai.parsers.evaluate import compare
from taxai.parsers.money import AmountError, parse_amount, parse_date
from taxai.parsers.normalize import counterparty, normalize_txn_values, parse_narration, ref_key, tax_id
from taxai.sandbox_tasks import pdf_extract
from taxai.synthetic import generate
from taxai.synthetic.types import csv_bytes


def _pages(f):
    return pdf_extract(f.data, {})["pages"] if f.filename.endswith(".pdf") else None


def _parse(f, doc_type=None):
    return registry.parse(doc_type or f.doc_type, f.filename, f.mime, f.data, _pages(f))


_cache: dict = {}


def _pack(name):
    if name not in _cache:
        _cache[name] = generate(name)
    return _cache[name]


# ---------------------------------------------------------------- numbers & dates

@pytest.mark.parametrize("raw,paise,drcr", [
    ("1,23,456.78", 12345678, None), ("12,34,56,789.00", 123456789 * 100, None), ("123456.78", 12345678, None),
    ("(1,234.50)", -123450, None), ("-1,234.50", -123450, None), ("1,234.00 Dr", 123400, "dr"), ("5,000.00Cr", 500000, "cr"),
    ("₹ 2,500", 250000, None), ("Rs. 99.9", 9990, None), ("INR 1,00,000.00", 10000000, None), ("0.005", 1, None),
    ("1,000.00-", -100000, None), (1234.56, 123456, None), (17, 1700, None), ("", None, None), ("-", None, None),
])
def test_indian_amounts_to_integer_paise(raw, paise, drcr):
    assert parse_amount(raw) == (paise, drcr)


@pytest.mark.parametrize("raw", ["12.34.56", "abc", "1,2,3,4.5x", "1..2"])
def test_garbage_amount_rejected(raw):
    with pytest.raises(AmountError):
        parse_amount(raw)


@pytest.mark.parametrize("raw,want", [
    ("01/04/2025", date(2025, 4, 1)), ("01-04-25", date(2025, 4, 1)), ("1-Apr-2025", date(2025, 4, 1)),
    ("01 Apr 25", date(2025, 4, 1)), ("2025-04-01", date(2025, 4, 1)), ("2025-04-01T00:00:00", date(2025, 4, 1)),
    ("31.03.2026", date(2026, 3, 31)), ("05/12/2025", date(2025, 12, 5)), ("31/02/2025", None), ("Opening", None),
])
def test_indian_day_first_dates(raw, want):
    assert parse_date(raw) == want


# ---------------------------------------------------------------- truth recovery (field- and transaction-level)

def _ids(files):
    return [f.filename for f in files]


EVAL = generate("eval")


@pytest.mark.parametrize("f", EVAL, ids=_ids(EVAL))
def test_T002_parser_recovers_truth_exact_paise(f):
    res = _parse(f)
    errs = compare(f.truth, res)
    assert not errs, "\n".join(errs[:20])
    assert res.parser_version


@pytest.mark.parametrize("pack", ["bank_vs_books", "gst", "multilingual", "ais_26as", "demo", "income"])
def test_parsers_recover_truth_across_packs(pack):
    for f in _pack(pack):
        res = _parse(f)
        errs = compare(f.truth, res)
        assert not errs, f"{f.filename}: " + "\n".join(errs[:10])


@pytest.mark.parametrize("f", EVAL, ids=_ids(EVAL))
def test_detect_identifies_doc_type(f):
    ranked = registry.detect(f.filename, f.mime, f.data, _pages(f))
    assert ranked and ranked[0][0] == f.doc_type and ranked[0][1] >= registry.MIN_SCORE, ranked[:3]


def test_detect_without_filename_hints():
    for f in EVAL:
        if f.filename.endswith(".pdf"):
            ranked = registry.detect("upload.pdf", f.mime, f.data, _pages(f))
            assert ranked[0][0] == f.doc_type, (f.filename, ranked[:3])


# ---------------------------------------------------------------- provenance (AI-03 / T-003)

def test_T003_every_pdf_value_has_page_bbox_snippet():
    for f in EVAL:
        if not f.filename.endswith(".pdf"):
            continue
        pages = {p["page_no"]: p for p in _pages(f)}
        res = registry.parse(f.doc_type, f.filename, f.mime, f.data, list(pages.values()))
        for fl in res.fields:
            if fl.extractor in ("computed", "derived"):  # totals summed from rows / values derived from others
                assert fl.snippet.startswith(fl.extractor + ":")
                continue
            assert fl.page_no in pages and fl.snippet, (f.filename, fl.field_key)
            x0, y0, x1, y1 = fl.bbox
            pg = pages[fl.page_no]
            assert 0 <= x0 < x1 <= pg["width"] and 0 <= y0 < y1 <= pg["height"], (f.filename, fl.field_key, fl.bbox)
        for t in res.transactions:
            assert t.page_no in pages and t.bbox and t.snippet, (f.filename, t.row_index)
            if f.doc_type == "bank_statement":  # the amount box sits inside the row box
                ax0, ay0, ax1, ay1 = t.extra["amount_bbox"]
                rx0, ry0, rx1, ry1 = t.bbox
                assert rx0 <= ax0 and ay1 <= ry1 + 0.01 and ax1 <= rx1


def test_bbox_points_at_the_printed_value():
    f = next(f for f in EVAL if f.doc_type == "bank_statement" and f.truth.get("layout") == "A")
    pages = _pages(f)
    res = registry.parse(f.doc_type, f.filename, f.mime, f.data, pages)
    import pymupdf as fitz
    doc = fitz.open(stream=f.data, filetype="pdf")
    fld = res.field("closing_balance")
    clip = doc[fld.page_no - 1].get_text("text", clip=fitz.Rect(*fld.bbox)).strip()
    assert clip == fld.value_text
    t = res.transactions[5]
    amt = doc[t.page_no - 1].get_text("text", clip=fitz.Rect(*t.extra["amount_bbox"])).strip()
    assert parse_amount(amt)[0] == t.amount_paise


def test_tabular_provenance_is_cell_reference():
    f = next(f for f in EVAL if f.doc_type == "bank_statement" and f.filename.endswith(".xlsx"))
    res = _parse(f)
    t = res.transactions[0]
    ref = t.extra["source_ref"]
    assert ref["sheet"] == "Statement" and ref["row"] == 11 and ref["cells"]["date"] == "Statement!A11"
    assert t.snippet.startswith("[Statement!A11]") and t.page_no is None and t.bbox is None
    c = next(f for f in EVAL if f.doc_type == "ledger" and f.filename.endswith(".csv"))
    r2 = _parse(c)
    assert r2.transactions[0].extra["source_ref"]["cells"]["debit"].startswith("row ")
    assert r2.field("opening_balance").snippet.startswith("[row ")


def test_F015_wrapped_narrations_and_repeated_headers_keep_row_boundaries():
    f = next(f for f in _pack("bank_vs_books") if f.truth.get("layout") == "A" and "duplicate_of" not in f.truth
             and "version_of" not in f.truth)
    pages = _pages(f)
    assert len(pages) >= 3
    assert sum("Withdrawal Amt." in p["text"] for p in pages) == len(pages)  # header repeated on each page
    res = registry.parse(f.doc_type, f.filename, f.mime, f.data, pages)
    wrapped = [t for t in res.transactions if len(t.snippet.split(" | ")) > 1]
    assert wrapped, "expected multi-line narrations"
    assert {t.page_no for t in res.transactions} == {p["page_no"] for p in pages}
    assert not res.warnings


# ---------------------------------------------------------------- totals reconciliation (F-015)

def test_F015_corrupted_closing_balance_raises_warning():
    f = next(f for f in EVAL if f.doc_type == "bank_statement" and f.filename.endswith(".csv"))
    text = f.data.decode()
    closing = f.truth["fields"]["closing_balance"]
    from taxai.synthetic.pdf import fmt_inr
    bad = text.replace(f"Closing Balance,\"{fmt_inr(closing)}\"", f"Closing Balance,\"{fmt_inr(closing + 99900)}\"")
    assert bad != text
    res = registry.parse("bank_statement", f.filename, f.mime, bad.encode(), None)
    assert "closing_balance_mismatch" in res.warning_codes()
    assert res.field("closing_balance").confidence < 0.9


def test_F015_corrupted_running_balance_and_totals():
    tam = {f.filename.split("_")[1]: f for f in _pack("tampered")}
    r = _parse(tam["balance"])
    k = tam["balance"].truth["planted"][0]["row_index"]
    assert any(w.startswith(f"running_balance_break: row {k + 1} ") for w in r.warnings)
    assert r.transactions[k].extra["balance_break"] is True
    assert "closing_balance_mismatch" in r.warning_codes()
    r = _parse(tam["dates"])
    m = tam["dates"].truth["planted"][0]["row_index"]
    assert any(w.startswith(f"date_out_of_sequence: row {m + 1} ") for w in r.warnings)
    assert "totals_mismatch" in _parse(tam["form26as"]).warning_codes()
    assert "summary_mismatch" in _parse(tam["ais"]).warning_codes()
    assert "summary_mismatch" in _parse(tam["gstr2b"]).warning_codes()
    assert "totals_mismatch" in _parse(tam["purchase"]).warning_codes()
    for f in EVAL:  # clean documents reconcile
        if f.doc_type != "ais" or not f.filename.endswith(".pdf"):
            assert not (_parse(f).warning_codes() & {"totals_mismatch", "summary_mismatch", "closing_balance_mismatch",
                                                     "running_balance_break"}), f.filename


def test_F015_ledger_and_invoice_totals_checked():
    led = next(f for f in EVAL if f.doc_type == "ledger" and f.filename.endswith(".csv"))
    lines = led.data.decode().splitlines()
    i = next(n for n, l in enumerate(lines) if l.startswith(",Total,"))
    parts = lines[i].split(",")
    parts[4] = str(float(parts[4]) + 10)
    lines[i] = ",".join(parts)
    res = registry.parse("ledger", led.filename, led.mime, ("\n".join(lines) + "\n").encode(), None)
    assert "totals_mismatch" in res.warning_codes()


# ---------------------------------------------------------------- Form 26AS / 168 year sensitivity (F-021, T-008)

def test_F021_form26as_period_fields_and_variant():
    files = _pack("ais_26as")
    ok = next(f for f in files if f.doc_type == "form26as" and f.filename.endswith(".txt") and not f.truth.get("wrong_year"))
    wrong = next(f for f in files if f.truth.get("wrong_year"))
    r_ok, r_wrong = _parse(ok), _parse(wrong)
    assert (r_ok.value("financial_year"), r_ok.value("assessment_year"), r_ok.value("form_variant")) == ("2025-26", "2026-27", "form26as")
    assert (r_wrong.value("financial_year"), r_wrong.value("assessment_year")) == ("2024-25", "2025-26")
    f168 = next(f for f in EVAL if "form168" in f.filename)
    r = _parse(f168)
    assert (r.value("form_variant"), r.value("tax_year"), r.value("financial_year")) == ("form168", "2026-27", "2026-27")
    assert {t.section for t in r.transactions} <= {"392", "393(1)"}


def test_T008_period_check_blocks_wrong_year():
    from types import SimpleNamespace
    from taxai.parsers.stages import period_check
    files = _pack("ais_26as")
    wrong = next(f for f in files if f.truth.get("wrong_year"))
    eng = SimpleNamespace(financial_year="2025-26", tax_law="ITA1961")
    reason = period_check("form26as", _parse(wrong), eng)
    assert reason and reason.startswith("wrong_year:") and "2024-25" in reason and "2025-26" in reason
    ok = next(f for f in files if f.doc_type == "form26as" and f.filename.endswith(".txt") and not f.truth.get("wrong_year"))
    assert period_check("form26as", _parse(ok), eng) is None
    # a statement with no recognisable period is flagged for review, never silently accepted
    nohdr = b"\n".join(l for l in ok.data.split(b"\n") if b"Year" not in l)
    r = registry.parse("form26as", "x.txt", "text/plain", nohdr, None)
    assert period_check("form26as", r, eng) is None and "period_unverified" in r.warning_codes()
    # other year-bearing documents go to review instead of being blocked
    ais = next(f for f in files if f.filename.endswith(".json"))
    r = _parse(ais)
    assert period_check("ais", r, SimpleNamespace(financial_year="2024-25", tax_law="ITA1961")) is None
    assert "period_mismatch" in r.warning_codes()


# ---------------------------------------------------------------- AIS / TIS (F-020)

def test_F020_ais_import_reconciles_against_summary():
    files = _pack("ais_26as")
    j = next(f for f in files if f.filename.endswith(".json"))
    res = _parse(j)
    summary = {f.field_key: f.value_paise for f in res.fields if f.field_key.startswith("summary.")}
    for code, total in summary.items():
        assert total == sum(t.amount_paise for t in res.transactions if t.section == code[8:])
    assert not res.warnings
    doc = json.loads(j.data)
    doc["tdsTcsInformation"][0]["details"][0]["amountPaidCredited"] = 1.0
    bad = registry.parse("ais", j.filename, j.mime, json.dumps(doc).encode(), None)
    assert {"totals_mismatch", "summary_mismatch"} <= bad.warning_codes()
    csvf = next(f for f in files if f.doc_type == "ais" and f.filename.endswith(".csv"))
    rows = csvf.data.decode().splitlines()
    i = next(n for n, l in enumerate(rows) if l.startswith("TDS-192,") and l.count(",") == 3)
    rows[i] = rows[i].rsplit(",", 1)[0] + ",1.00"
    bad = registry.parse("ais", csvf.filename, csvf.mime, ("\n".join(rows) + "\n").encode(), None)
    assert "summary_mismatch" in bad.warning_codes()


def test_tis_modified_values_flagged():
    t = next(f for f in EVAL if f.doc_type == "tis" and f.filename.endswith(".pdf"))
    res = _parse(t)
    mod = [x for x in res.transactions if x.extra.get("modified_by_feedback")]
    assert [x.description for x in mod] == ["Interest from savings bank"]


# ---------------------------------------------------------------- GSTR-2B (F-028 parse side)

def test_F028_gstr2b_rows_carry_period_and_tax_split():
    j = next(f for f in _pack("gst") if f.filename.endswith(".json"))
    x = next(f for f in _pack("gst") if f.filename.startswith("GSTR2B") and f.filename.endswith(".xlsx"))
    rj, rx = _parse(j), _parse(x)
    assert rj.value("return_period") == rx.value("return_period") == "2026-03"
    assert [(t.reference, t.amount_paise, t.tax_paise) for t in rj.transactions] == \
           [(t.reference, t.amount_paise, t.tax_paise) for t in rx.transactions]
    for t in rj.transactions:
        e = t.extra
        assert e["tax_period"] == "2026-03" and e["taxable_paise"] + t.tax_paise == t.amount_paise
        assert t.tax_id and len(t.tax_id) == 15
    pm = next(l for l in j.truth["labels"] if l["kind"] == "period_mismatch")
    row = next(t for t in rj.transactions if t.reference == pm["invoice_number"])
    assert row.extra["invoice_period"] != row.extra["tax_period"]


def test_purchase_register_and_sales_register():
    pr = next(f for f in _pack("gst") if f.doc_type == "purchase_register")
    res = _parse(pr)
    assert res.doc_type == "purchase_register" and all(t.source_kind == "purchase" and t.direction == "dr" for t in res.transactions)
    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(pr.data))
    wb.active["A3"] = "Sales Register"
    buf = io.BytesIO()
    wb.save(buf)
    res = registry.parse("purchase_register", "sales.xlsx", pr.mime, buf.getvalue(), None)
    assert res.doc_type == "sales_register" and all(t.source_kind == "sales" and t.direction == "cr" for t in res.transactions)


# ---------------------------------------------------------------- robustness & normalisation

@pytest.mark.parametrize("doc_type", sorted(registry.PARSERS))
def test_parsers_never_crash_on_garbage(doc_type):
    for name, data in [("x.csv", b"a,b\n1,2\n"), ("x.json", b"{\"a\": [1, 2]}"), ("x.txt", b"hello^world\n"),
                       ("x.json", b"{not json")]:
        res = registry.parse(doc_type, name, None, data, None)
        assert isinstance(res.warnings, list)
    res = registry.parse(doc_type, "x.pdf", "application/pdf", b"%PDF-1.4", [{"page_no": 1, "width": 595, "height": 842,
                                                                              "text": "", "words": []}])
    assert res.transactions == []


def test_unknown_doc_type():
    assert registry.parse("nope", "a.csv", None, b"", None).warning_codes() == {"unsupported_type"}
    assert registry.best("a.csv", "text/csv", b"date,amount\n2025-04-01,100\n", None)[0] is None


def test_hindi_bank_statement_parsed():
    files = _pack("multilingual")
    csvf = next(f for f in files if f.filename.endswith(".csv"))
    res = _parse(csvf)
    assert res.value("opening_balance") == csvf.truth["fields"]["opening_balance"]
    assert len(res.transactions) == len(csvf.truth["transactions"])


def test_normalize_helpers():
    assert tax_id(" 27abcde1234f1z5 ")[0] == "27ABCDE1234F1Z5"
    from taxai.synthetic.ids import gstin
    g = gstin("27", "ABCPK1234F")
    assert tax_id(g) == (g, "gstin") and tax_id("ABCPK1234F") == ("ABCPK1234F", "pan")
    assert tax_id("PNEA12345B") == ("PNEA12345B", "tan") and tax_id("XYZ")[1] is None
    assert ref_key("INV/25-26/0042") == ref_key("inv-25-26-42") == "INV252642"
    assert counterparty("ACME TRADERS PRIVATE LIMITED") == "Acme Traders Pvt Ltd"
    assert counterparty("ganga textiles llp.") == "Ganga Textiles LLP"
    assert parse_narration("NEFT CR/SDCBR139063528166/NILGIRI ELECTRICALS ENTERPRISES/INV 101") == \
        ("NILGIRI ELECTRICALS ENTERPRISES", "SDCBR139063528166")
    assert parse_narration("UPI/979630028346/HOMEWARE BAZAAR/homeware@oksynth/Payment") == ("HOMEWARE BAZAAR", "979630028346")
    v = normalize_txn_values("bank", "IMPS/P2A/238117635353/SIDDHARTH PATIL/RENT APR25", None, None, None, {})
    assert (v["counterparty"], v["reference"]) == ("Siddharth Patil", "238117635353")
    assert normalize_txn_values("bank", "x", "A", "r", None, v["extra"]) == normalize_txn_values(
        "bank", "x", "A", "r", None, normalize_txn_values("bank", "x", "A", "r", None, v["extra"])["extra"])


def test_csv_bytes_helper_roundtrip():
    assert csv_bytes([["a", "1,23,456.78"]]) == b'a,"1,23,456.78"\n'
    _ = copy
