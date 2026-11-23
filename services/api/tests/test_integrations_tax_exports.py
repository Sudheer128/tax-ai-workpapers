"""F-047 tax software exports: ITR JSON (draft mapping) from verified data only, generic mapped CSV/XLSX, and a
reject report for every export ("Versioned mapping with reject report"). Unverified data is never exported."""
import csv
import io
import json
import re
import uuid

import openpyxl

from helpers import make_pdf
from taxai.db import tenant_session
from taxai.integrations import taxexport
from taxai.models import Document, ExtractedField, Transaction
from test_integrations_kit import setup_firm, upload


def _field(db, fid, doc_id, key, status, paise=None, text=None, page=1):
    db.add(ExtractedField(firm_id=fid, document_id=doc_id, field_key=key, data_type="money" if paise is not None else "text",
                          value_paise=paise, value_text=text, confidence=0.99, page_no=page, bbox=[10, 10, 50, 20],
                          snippet=text or str(paise), extractor="test", parser_version="t-1", status=status))


def _seed(app):
    admin, cl, eng = setup_firm(app)
    f16 = upload(admin, eng["id"], "form16.pdf", make_pdf(["Form 16 synthetic"]), "application/pdf")
    f16b = upload(admin, eng["id"], "form16-b.pdf", make_pdf(["Form 16 second employer"]), "application/pdf")
    as26 = upload(admin, eng["id"], "26as.pdf", make_pdf(["26AS synthetic"]), "application/pdf")
    as26_review = upload(admin, eng["id"], "26as-review.pdf", make_pdf(["26AS needing review"]), "application/pdf")
    fid, eid = uuid.UUID(admin.firm_id), uuid.UUID(eng["id"])
    d1, d2, d3, d4 = (uuid.UUID(x["id"]) for x in (f16, f16b, as26, as26_review))
    with tenant_session(fid) as db:
        _field(db, fid, d1, "employee_pan", "confirmed", text="ABCPK1234F")
        _field(db, fid, d1, "employee_name", "confirmed", text="Ravi Kumar")
        _field(db, fid, d1, "gross_salary", "confirmed", paise=120000050)          # Rs 12,00,000.50
        _field(db, fid, d1, "standard_deduction", "corrected", paise=5000000)
        _field(db, fid, d1, "employer_tan", "confirmed", text="DELA12345B")
        _field(db, fid, d1, "employer_name", "auto", text="Synthetic Employer Ltd")  # unverified -> rejected
        _field(db, fid, d1, "tds_salary", "confirmed", paise=8500000)
        _field(db, fid, d1, "deduction_80c", "needs_review", paise=15000000)         # unverified -> rejected
        _field(db, fid, d1, "professional_tax", "confirmed", paise=-250000)          # invalid -> rejected
        _field(db, fid, d1, "employer_address", "confirmed", text="Somewhere")        # unmapped -> rejected
        _field(db, fid, d2, "gross_salary", "confirmed", paise=30000000)              # second employer: summed
        _field(db, fid, d2, "employer_tan", "confirmed", text="BAD-TAN")              # invalid
        _field(db, fid, d2, "tds_salary", "confirmed", paise=100000)
        _field(db, fid, d2, "deduction_80d", "confirmed", paise=2500000)
        db.get(Document, d4).status = "needs_review"
        base = dict(firm_id=fid, engagement_id=eid, source_kind="26as", parser_version="t-1", direction="cr", page_no=1)
        db.add(Transaction(document_id=d3, row_index=1, amount_paise=5000000, tax_paise=500000, tax_id="MUMB54321C",
                           section="194A", counterparty="Synthetic Bank", **base))
        db.add(Transaction(document_id=d3, row_index=2, amount_paise=100000, tax_paise=10000, tax_id="NOTATAN",
                           section="194A", **base))
        db.add(Transaction(document_id=d3, row_index=3, amount_paise=120000000, tax_paise=8500000, tax_id="DELA12345B",
                           section="192", **base))
        db.add(Transaction(document_id=d4, row_index=1, amount_paise=900000, tax_paise=90000, tax_id="PUNE11111D",
                           section="194", **base))
    return admin, eng


def _reasons(rejects):
    return [r["reason"].split(":")[0] for r in rejects]


def test_F047_itr_json_from_verified_data_only_with_reject_report(app):
    admin, eng = _seed(app)
    r = admin.get(f"/v1/engagements/{eng['id']}/exports/itr.json")
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["mapping"] == {"code": "IN-ITR1-JSON", "version": taxexport.ITR_MAPPING_VERSION,
                              "status": "draft – validate against the current Income Tax Department schema", "form": "ITR1"}
    assert out["draft"] is True
    itr = out["itr"]["ITR"]["ITR1"]
    assert itr["Form_ITR1"]["AssessmentYear"] == "2026" and itr["Form_ITR1"]["FormName"] == "ITR-1"
    assert itr["PersonalInfo"]["PAN"] == "ABCPK1234F"
    inc = itr["ITR1_IncomeDeductions"]
    assert inc["GrossSalary"] == 1500001  # (120000050 + 30000000) paise summed exactly, half-up to rupees
    assert inc["DeductionUs16ia"] == 50000
    assert "ProfessionalTaxUs16iii" not in inc  # invalid value not exported
    assert inc["UsrDeductUndChapVIA"] == {"Section80D": 25000, "TotalChapVIADeductions": 25000}  # 80C unverified
    sal = itr["TDSonSalaries"]["TDSonSalary"]
    assert [s["EmployerOrDeductorOrCollectDetl"]["TAN"] for s in sal] == ["DELA12345B"]
    assert sal[0]["TotalTDSSal"] == 85000 and sal[0]["EmployerOrDeductorOrCollectDetl"]["EmployerOrDeductorOrCollecterName"] == ""
    oth = itr["TDSonOthThanSals"]["TDSonOthThanSal"]
    assert oth == [{"EmployerOrDeductorOrCollectDetl": {"TAN": "MUMB54321C", "EmployerOrDeductorOrCollecterName": "Synthetic Bank"},
                    "AmtForTaxDeduct": 50000, "DeductedYr": "2025", "TotTDSOnAmtPaid": 5000, "ClaimOutOfTotTDSOnAmtPaid": 5000}]
    assert itr["TaxPaid"]["TaxesPaid"]["TDS"] == 90000 and itr["TaxPaid"]["TaxesPaid"]["TotalTaxesPaid"] == 90000
    rej = out["reject_report"]
    reasons = _reasons(rej)
    for expected in ("unverified", "invalid", "unmapped", "incomplete", "duplicate source", "warning"):
        assert expected in reasons, (expected, reasons)
    by_key = {r.get("field_key"): r for r in rej if r.get("field_key")}
    assert by_key["deduction_80c"]["reason"].startswith("unverified") and by_key["employer_name"]["reason"].startswith("unverified")
    assert "negative" in by_key["professional_tax"]["reason"] and by_key["employer_address"]["reason"].startswith("unmapped")
    assert any("PUNE11111D" not in json.dumps(itr) and r.get("transaction_id") and "needs_review" in r["reason"] for r in rej)
    assert not re.search(r"150000", json.dumps(itr))  # the unverified 80C amount is nowhere in the export
    assert "IncChrgSal" not in sal[0]  # unknown income is left out (and reported), never filled with 0
    run = admin.get(f"/v1/exports/{out['export_run_id']}").json()
    assert run["mapping_version"] == taxexport.ITR_MAPPING_VERSION and run["rejected_count"] == len(rej)
    assert len(run["output_sha256"]) == 64


def test_F047_conflicting_identity_values_are_rejected_not_guessed(app):
    admin, eng = _seed(app)
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        doc = db.query(Document).filter(Document.original_filename == "form16-b.pdf").one()
        _field(db, doc.firm_id, doc.id, "employee_pan", "confirmed", text="ZZZPX9999Q")
    out = admin.get(f"/v1/engagements/{eng['id']}/exports/itr.json").json()
    assert "PAN" not in out["itr"]["ITR"]["ITR1"].get("PersonalInfo", {})
    assert sum(1 for r in out["reject_report"] if r["reason"].startswith("conflict")) == 2


def test_F047_ita2025_and_unknown_forms_export_nothing(app):
    admin, cl, eng = setup_firm(app)
    eng26 = admin.post("/v1/engagements", json={"client_id": cl["id"], "name": "TY 2026-27", "financial_year": "2026-27"}).json()
    out = admin.get(f"/v1/engagements/{eng26['id']}/exports/itr.json").json()
    assert out["itr"] is None and "ITA2025" in out["reject_report"][0]["reason"]
    out = admin.get(f"/v1/engagements/{eng['id']}/exports/itr.json?form=ITR3").json()
    assert out["itr"] is None and "only ITR1" in out["reject_report"][0]["reason"]


def test_F047_generic_csv_and_xlsx_exports_with_reject_report(app):
    admin, eng = _seed(app)
    r = admin.get(f"/v1/engagements/{eng['id']}/exports/tax-software?format=csv")
    assert r.status_code == 200 and r.headers["x-taxai-mapping"] == "IN-GENERIC-TAX@1.0"
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    codes = {x["item_code"] for x in rows}
    assert {"ID.PAN", "SAL.GROSS", "SAL.STD_DED", "VIA.80D", "TDS192", "TDS_OTH"} <= codes
    assert "VIA.80C" not in codes and "SAL.PROF_TAX" not in codes
    gross = next(x for x in rows if x["item_code"] == "SAL.GROSS")
    assert gross["value_paise"] == "150000050" and gross["value_rupees"] == "1500000.50"
    n_rej = int(r.headers["x-taxai-reject-count"])
    run = admin.get(f"/v1/exports/{r.headers['x-taxai-export-run']}").json()
    assert run["rejected_count"] == n_rej > 0 and run["kind"] == "tax_software_csv"
    x = admin.get(f"/v1/engagements/{eng['id']}/exports/tax-software?format=xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames == ["Export", "Rejects", "About"]
    assert wb["Rejects"].max_row - 1 == n_rej
    assert admin.get(f"/v1/engagements/{eng['id']}/exports/tax-software?format=pdf").status_code == 422
    kinds = [e["kind"] for e in admin.get(f"/v1/engagements/{eng['id']}/exports").json()]
    assert kinds == ["tax_software_csv", "tax_software_xlsx"]


def test_F047_superseded_documents_excluded(app):
    admin, eng = _seed(app)
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        old = db.query(Document).filter(Document.original_filename == "form16-b.pdf").one()
        new = db.query(Document).filter(Document.original_filename == "form16.pdf").one()
        new.version_of = old.id  # form16.pdf is a revised version of form16-b.pdf
    itr = admin.get(f"/v1/engagements/{eng['id']}/exports/itr.json").json()["itr"]["ITR"]["ITR1"]
    assert itr["ITR1_IncomeDeductions"]["GrossSalary"] == 1200001
    assert "Section80D" not in itr["ITR1_IncomeDeductions"].get("UsrDeductUndChapVIA", {})
