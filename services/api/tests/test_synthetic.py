"""DOCAI-A synthetic data generator: packs, determinism, watermark, fictitious-but-valid identifiers, planted labels."""
import csv
import io
import json
import re

import pytest

from taxai.synthetic import PACKS, WATERMARK, generate
from taxai.synthetic.ids import valid_gstin
from taxai.synthetic.scenario import build

PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")
TAN = re.compile(r"^[A-Z]{4}\d{5}[A-Z]$")


@pytest.fixture(scope="module")
def packs():
    return {p: generate(p) for p in PACKS}


def _text_of(f) -> str:
    if f.filename.endswith(".pdf"):
        import pymupdf as fitz
        return "\n".join(p.get_text() for p in fitz.open(stream=f.data, filetype="pdf"))
    if f.filename.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(f.data), read_only=True)
        return "\n".join(str(c) for ws in wb.worksheets for r in ws.iter_rows(values_only=True) for c in r if c)
    return f.data.decode("utf-8")


def test_every_pack_generates_with_truth(packs):
    expected_types = {
        "demo": {"form16", "bank_statement", "ledger", "ais", "form26as", "rent_receipt", "salary_slip", "invoice"},
        "bank_vs_books": {"bank_statement", "ledger"},
        "ais_26as": {"ais", "tis", "form26as", "form16"},
        "gst": {"gstr2b", "purchase_register", "invoice"},
        "eval": {"bank_statement", "ledger", "form16", "ais", "tis", "form26as", "gstr2b", "purchase_register",
                 "invoice", "salary_slip", "rent_receipt", "capital_gains"},
        "multilingual": {"bank_statement", "rent_receipt", "salary_slip"},
        "tampered": {"bank_statement", "form26as", "ais", "gstr2b", "purchase_register"},
        "income": {"form16", "salary_slip", "form26as", "ais", "tis", "bank_statement", "capital_gains", "rent_receipt"},
    }
    for name, files in packs.items():
        assert files, name
        assert {f.doc_type for f in files} == expected_types[name], name
        assert len({f.filename for f in files}) == len(files), f"{name}: duplicate filenames"
        for f in files:
            assert f.data and f.truth["doc_type"] == f.doc_type and f.truth["synthetic"] is True
            assert "fields" in f.truth and "transactions" in f.truth
            assert f.filename.rsplit(".", 1)[-1] in {"pdf", "csv", "xlsx", "json", "txt"}


def test_formats_cover_spec(packs):
    fmts = {(f.doc_type, f.filename.rsplit(".", 1)[-1]) for p in packs.values() for f in p}
    for need in [("bank_statement", "pdf"), ("bank_statement", "csv"), ("bank_statement", "xlsx"), ("ledger", "csv"),
                 ("ledger", "xlsx"), ("ledger", "pdf"), ("form16", "pdf"), ("ais", "json"), ("ais", "csv"), ("ais", "pdf"),
                 ("tis", "pdf"), ("form26as", "txt"), ("form26as", "pdf"), ("gstr2b", "json"), ("gstr2b", "xlsx"),
                 ("purchase_register", "xlsx"), ("invoice", "pdf"), ("salary_slip", "pdf"), ("rent_receipt", "pdf"),
                 ("capital_gains", "pdf"), ("capital_gains", "csv")]:
        assert need in fmts, need
    layouts = {f.truth.get("layout") for f in packs["eval"] if f.doc_type == "bank_statement"}
    assert {"A", "B"} <= layouts


def test_deterministic_given_seed():
    for p in PACKS:
        a, b = generate(p, seed=7), generate(p, seed=7)
        assert [(f.filename, f.data, json.dumps(f.truth, sort_keys=True, default=str)) for f in a] == \
               [(f.filename, f.data, json.dumps(f.truth, sort_keys=True, default=str)) for f in b], p
    assert generate("demo", seed=1)[0].data != generate("demo", seed=2)[0].data


def test_every_file_is_watermarked(packs):
    for p in packs.values():
        for f in p:
            assert "SYNTHETIC SAMPLE" in _text_of(f), f.filename


def test_identifiers_are_valid_format_and_fictitious():
    for seed in (1, 2, 3):
        sc = build(seed)
        assert PAN.match(sc.taxpayer.pan) and sc.taxpayer.pan[3] == "P"
        assert PAN.match(sc.employer.pan) and sc.employer.pan[3] == "C"
        assert TAN.match(sc.employer.tan)
        assert valid_gstin(sc.business.gstin) and sc.business.gstin[2:12] == sc.taxpayer.pan
        assert all(valid_gstin(s.gstin) for s in sc.suppliers)
        assert sc.savings.bank_name.endswith("Bank") and "Synthetic" in sc.current.bank_name
        assert sc.savings.masked.startswith("XXXX")


def test_running_balances_consistent_in_truth(packs):
    for f in packs["eval"]:
        if f.doc_type != "bank_statement":
            continue
        tx = f.truth["transactions"]
        bal = f.truth["fields"]["opening_balance"]
        for t in tx:
            bal += t["amount_paise"] if t["direction"] == "cr" else -t["amount_paise"]
            assert bal == t["balance_paise"]
        assert bal == f.truth["fields"]["closing_balance"]
        assert len({t["txn_date"][:7] for t in tx}) == 12  # a full year of activity


def test_bank_vs_books_planted_discrepancies(packs):
    files = {f.filename: f for f in packs["bank_vs_books"]}
    ledger = next(f for f in files.values() if f.doc_type == "ledger")
    kinds = [d["kind"] for d in ledger.truth["discrepancies"]]
    for k in ("missing_in_books", "missing_in_bank", "amount_mismatch", "date_shift_within_window",
              "date_shift_outside_window", "ambiguous_near_match"):
        assert k in kinds, k
    bank = next(f for f in files.values() if f.doc_type == "bank_statement" and f.truth.get("layout") == "A"
                and "duplicate_of" not in f.truth and "version_of" not in f.truth)
    btx, ltx = bank.truth["transactions"], ledger.truth["transactions"]
    for d in ledger.truth["discrepancies"]:
        if d["kind"] == "amount_mismatch":
            assert ltx[d["ledger_row"]]["amount_paise"] - btx[d["bank_row"]]["amount_paise"] == d["diff_paise"] != 0
        if d["kind"].startswith("date_shift"):
            within = d["kind"].endswith("within_window")
            assert (abs(d["days"]) <= 3) == within
        if d["kind"] == "ambiguous_near_match":
            amts = {ltx[i]["amount_paise"] for i in d["ledger_rows"]}
            assert amts == {btx[d["bank_row"]]["amount_paise"]} and len(d["ledger_rows"]) == 2
    dup = next(f for f in files.values() if f.truth.get("duplicate_of"))
    assert dup.data == files[dup.truth["duplicate_of"]].data
    rev = next(f for f in files.values() if f.truth.get("version_of"))
    assert rev.data != files[rev.truth["version_of"]].data and rev.truth["changed_rows"]
    assert "REVISED" in _text_of(rev)


def test_ais_26as_pack_has_wrong_year_and_labels(packs):
    files = packs["ais_26as"]
    wrong = [f for f in files if f.truth.get("wrong_year")]
    assert len(wrong) == 1 and wrong[0].truth["fields"]["financial_year"] == "2024-25"
    assert b"Assessment Year^2025-26" in wrong[0].data  # year field present so wrong-year import is detectable
    ok26 = next(f for f in files if f.doc_type == "form26as" and f.filename.endswith(".txt") and not f.truth.get("wrong_year"))
    assert b"Assessment Year^2026-27" in ok26.data
    ais = next(f for f in files if f.filename.endswith(".json"))
    assert {p["kind"] for p in ais.truth["planted"]} == {"amount_mismatch_vs_26as"}
    assert {p["kind"] for p in ok26.truth["planted"]} == {"missing_in_26as"}
    # Form 168 (Income-tax Act 2025) is produced for tax years from 2026-27
    f168 = next(f for f in generate("ais_26as", fy="2026-27") if f.doc_type == "form26as" and f.filename.endswith(".txt")
                and not f.truth.get("wrong_year"))
    assert b"Form No. 168" in f168.data and b"Tax Year^2026-27" in f168.data


def test_income_pack_recon_labels(packs):
    files = packs["income"]
    labels = [lab for f in files for lab in f.truth.get("recon_labels", [])]
    assert {lab["recon_kind"] for lab in labels} == {"form16_vs_salary_slips", "ais_vs_26as", "tis_vs_ais",
                                                     "ais_interest_vs_bank", "capital_gains_vs_ais", "rent_vs_hra"}
    slips = [f for f in files if f.doc_type == "salary_slip"]
    periods = {f.truth["fields"]["pay_period"] for f in slips}
    miss, gap = (lab for lab in labels if lab["recon_kind"] == "form16_vs_salary_slips")
    assert len(slips) == 11 and miss["period"] not in periods and gap["period"] in periods
    bumped = next(f for f in slips if f.truth["fields"]["pay_period"] == gap["period"])
    assert bumped.truth["fields"]["tds"] == gap["slip_tax_paise"]
    # planted truths of the other packs are untouched (the income pack reuses the AIS / 26AS ones)
    ais = next(f for f in files if f.doc_type == "ais")
    assert {p["kind"] for p in ais.truth["planted"]} == {"amount_mismatch_vs_26as"}
    assert b"SFT-017" in ais.data and b"SFT-017" not in next(f for f in packs["ais_26as"] if f.doc_type == "ais").data


def test_gst_pack_labels(packs):
    g = next(f for f in packs["gst"] if f.filename.endswith(".json"))
    kinds = {l["kind"] for l in g.truth["labels"]}
    assert kinds == {"missing_in_2b", "missing_in_books", "taxable_value_mismatch", "invoice_number_format_variant",
                     "period_mismatch"}
    doc = json.loads(g.data)
    assert doc["data"]["rtnprd"] == "032026" and doc["data"]["docdata"]["b2b"]


def test_multilingual_pack_has_devanagari(packs):
    files = packs["multilingual"]
    csvf = next(f for f in files if f.filename.endswith(".csv"))
    rows = list(csv.reader(io.StringIO(csvf.data.decode("utf-8"))))
    assert any("दिनांक" in r for r in rows)
    from taxai.synthetic.pdf import devanagari_font
    pdf = next(f for f in files if f.doc_type == "bank_statement" and f.filename.endswith(".pdf"))
    if devanagari_font():
        assert "खाता" in _text_of(pdf) and pdf.truth["language"] == "hi"
    else:  # documented limitation: English labels, flagged in truth
        assert "limitation" in pdf.truth


def test_tampered_pack_labels(packs):
    kinds = {p["kind"] for f in packs["tampered"] for p in f.truth.get("planted", [])}
    for k in ("running_balance_break", "edited_date", "inconsistent_metadata", "incremental_update",
              "font_inconsistency", "deductor_total_mismatch", "summary_total_mismatch", "register_total_mismatch"):
        assert k in kinds, k
    meta = next(f for f in packs["tampered"] if "metadata" in f.filename)
    assert meta.data.count(b"%%EOF") > 1  # incremental update appended


def test_cli_writes_pack(tmp_path):
    from taxai.synthetic.__main__ import main
    assert main(["--pack", "gst", "--out", str(tmp_path / "gst")]) == 0
    names = {p.name for p in (tmp_path / "gst").iterdir()}
    assert "truth.json" in names and len(names) == len(generate("gst")) + 1
    truth = json.loads((tmp_path / "gst" / "truth.json").read_text(encoding="utf-8"))
    assert all(v["pack"] == "gst" for v in truth.values())


def test_unknown_pack_rejected():
    with pytest.raises(ValueError):
        generate("nope")


def test_synthetic_files_pass_upload_scanner(packs):
    from taxai.documents.scanning import sniff, structural_checks
    for p in packs.values():
        for f in p:
            mime = sniff(f.data, f.filename)
            structural_checks(f.data, mime)  # raises ScanError on active content / zip bombs / macros
    _ = WATERMARK
