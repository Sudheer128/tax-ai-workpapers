"""Feature A: more extracted fields.

A1 Form 16 Part B in full (typed, non-critical money fields with page / bbox / snippet evidence).
A2 generic `other.<label>` capture of every other labelled value: non-critical, never reviewed, and kept out of
   the export gate, the completeness score, the ITR export and the eval metrics.
"""
import io
import uuid

import pytest

from helpers import new_engagement, new_firm
from taxai.parsers import generic, registry
from taxai.parsers.base import CONF_TEXT, FieldOut, ParseResult
from taxai.parsers.form16 import PART_B
from taxai.parsers.source import Source
from taxai.synthetic import docs_tax
from taxai.synthetic.scenario import build
from test_docai_support import pages_of, pdf_pages

PART_B_KEYS = [k for k, _ in PART_B] + ["gross_salary", "standard_deduction", "income_chargeable_salaries",
                                        "total_taxable_income", "tax_payable", "tds_part_b"]
NOT_PRINTED = ["entertainment_allowance", "deduction_80ccc", "deduction_80ccd2", "deduction_80e", "deduction_80g",
               "deduction_80tta", "deduction_80ttb"]


@pytest.fixture(scope="module")
def form16():
    return docs_tax.form16_pdf(build(3, "2025-26"), "Form16_FY2025-26.pdf")


def _parse(f):
    return registry.parse("form16", f.filename, "application/pdf", f.data)


def _words_in(page: dict, bbox) -> str:
    x0, y0, x1, y1 = bbox
    return " ".join(w[4] for w in page["words"] if w[0] >= x0 - 1 and w[2] <= x1 + 1 and w[1] >= y0 - 1 and w[3] <= y1 + 1)


# ---------------------------------------------------------------- A1 Form 16 Part B

def test_form16_part_b_fields_exact_with_evidence(form16):
    res = _parse(form16)
    truth = form16.truth["fields"]
    pages = {p["page_no"]: p for p in pages_of(form16.data)}
    assert not res.warnings, res.warnings
    for key in PART_B_KEYS:
        if key not in truth:
            continue
        f = res.field(key)
        assert f is not None, key
        assert f.data_type == "money" and f.value_paise == truth[key], (key, f.value_paise, truth[key])
        assert f.page_no == 2 and f.bbox and f.snippet and f.confidence == CONF_TEXT, key
        # the evidence box holds exactly the printed amount
        assert _words_in(pages[2], f.bbox).replace(",", "") == f"{truth[key] // 100}.{truth[key] % 100:02d}", key
    # money is exact to the paisa and non-zero where the employee has something under the line
    for key in ("salary_17_1", "perquisites_17_2", "exemption_10_13a", "professional_tax", "deduction_80c",
                "deduction_80ccd1b", "deduction_80d", "deduction_via_total", "health_education_cess"):
        assert truth[key] > 0 and res.value(key) == truth[key]
    assert res.value("salary_17_1") + res.value("perquisites_17_2") + res.value("profits_17_3") == res.value("gross_salary")
    regime = res.field("tax_regime")
    assert regime.value_text == "old" and regime.extractor == "derived" and _words_in(pages[2], regime.bbox) == "Yes"
    # only the identifiers and totals that were critical before are critical now
    assert {f.field_key for f in res.fields if f.critical} == {"employer_tan", "employee_pan", "assessment_year",
                                                                "gross_salary", "tds_total"}


def test_form16_lines_not_printed_produce_no_field(form16):
    res = _parse(form16)
    keys = {f.field_key for f in res.fields}
    assert not keys & set(NOT_PRINTED) and not set(NOT_PRINTED) & set(form16.truth["fields"])
    # a short certificate: only what it prints, new regime from "opting out ... No"
    data = pdf_pages([["FORM NO. 16", "TAN of the Deductor: MUMA12345B", "PAN of the Employee: ABCPK1234F",
                       "Assessment Year 2026-27", "PART B", "Whether opting out of taxation u/s 115BAC(1A)? No",
                       "Gross Salary: 12,50,000.00", "Deduction under section 80CCD(2): 60,000.00",
                       "Total Taxable Income: 11,15,000.00", "Total Tax Deducted: 1,12,320.00"]])
    r = registry.parse("form16", "f16.pdf", "application/pdf", data, pages_of(data))
    assert r.value("tax_regime") == "new" and r.value("deduction_80ccd2") == 6000000
    assert r.value("total_taxable_income") == 111500000 and r.value("gross_salary") == 125000000
    part_b = {k for k, _ in PART_B} & {f.field_key for f in r.fields}
    assert part_b == {"deduction_80ccd2"}  # nothing defaults to 0
    assert "totals_mismatch" not in r.warning_codes()


def test_form16_gross_salary_cross_check_flags_a_wrong_split():
    data = pdf_pages([["FORM NO. 16", "TAN of the Deductor: MUMA12345B", "PAN of the Employee: ABCPK1234F",
                       "Assessment Year 2026-27", "PART B", "1. Gross Salary",
                       "(a) Salary as per provisions contained in section 17(1)     10,00,000.00",
                       "(b) Value of perquisites under section 17(2)     50,000.00",
                       "(d) Total     10,60,000.00", "Total Tax Deducted: 1,00,000.00"]])
    r = registry.parse("form16", "f16.pdf", "application/pdf", data, pages_of(data))
    assert r.value("gross_salary") == 106000000 and r.value("salary_17_1") == 100000000
    assert "totals_mismatch" in r.warning_codes() and r.field("gross_salary").confidence < 0.9


# ---------------------------------------------------------------- A2 generic `other.*` capture

def _other(res_or_fields) -> dict:
    fields = res_or_fields.fields if isinstance(res_or_fields, ParseResult) else res_or_fields
    return {f.field_key: f for f in fields if f.field_key.startswith("other.")}


def test_form16_other_fields_captured_with_evidence(form16):
    res = _parse(form16)
    other = _other(res)
    for key, want in form16.truth["other_fields"].items():
        assert key in other and other[key].value == want, (key, other.get(key))
    assert other["other.place"].data_type == "text"
    assert other["other.total_deduction_under_section_80c_80ccc_and_80ccd_1"].data_type == "money"
    assert other["other.date"].data_type == "date" and other["other.date"].value.isoformat() == "2026-06-15"
    for f in other.values():
        assert not f.critical and f.confidence == generic.CONF_OTHER < CONF_TEXT and f.extractor == "generic"
        assert f.page_no and f.bbox and f.snippet
    # nothing a typed field already holds is captured again
    typed = {(f.page_no, tuple(f.bbox)) for f in res.fields if not f.field_key.startswith("other.") and f.bbox}
    assert not typed & {(f.page_no, tuple(f.bbox)) for f in other.values()}


def _lines_source(lines):
    data = pdf_pages([lines])
    return Source("x.pdf", "application/pdf", data, pages_of(data))


def test_generic_capture_rules_on_text_layer():
    src = _lines_source(["Customer Care: 1800-123-4567", "Relationship Manager          Asha Rao",
                         "Total Due: 1,234.50", "Late Fee: 1,234.50 Dr", "Pages: 12", "Page 1 of 3",
                         "Narration: " + "x" * 120, "Branch: Pune", "Branch: Mumbai",
                         "01/04/2025          NEFT          1,000.00          2,000.00", "Meeting at 10:30 today",
                         "2. Less: Allowances to the extent exempt", "Next Review: 31/03/2026"])
    other = _other(generic.other_fields(src, ParseResult()))
    assert {k: f.value for k, f in other.items()} == {
        "other.customer_care": "1800-123-4567", "other.relationship_manager": "Asha Rao",
        "other.total_due": 123450, "other.late_fee": "1,234.50 Dr", "other.pages": "12", "other.branch": "Pune",
        "other.next_review": other["other.next_review"].value}
    assert other["other.total_due"].data_type == "money" and other["other.late_fee"].data_type == "text"
    assert other["other.pages"].data_type == "text"  # a bare number is never money
    assert other["other.next_review"].data_type == "date" and other["other.next_review"].value.isoformat() == "2026-03-31"
    # a value a typed field already holds, or a label naming a typed key, is skipped
    rm = other["other.relationship_manager"]
    res = ParseResult(fields=[FieldOut("rm_name", "text", value_text="Asha Rao", page_no=1, bbox=rm.bbox),
                              FieldOut("total_due", "money", value_paise=123450)])
    again = _other(generic.other_fields(src, res))
    assert "other.relationship_manager" not in again and "other.total_due" not in again and "other.branch" in again


def test_generic_capture_is_capped():
    lines = [f"Item {chr(65 + i // 26)}{chr(65 + i % 26)}: value {i}" for i in range(80)]
    data = pdf_pages([lines[:40], lines[40:]])
    src = Source("x.pdf", "application/pdf", data, pages_of(data))
    assert len(generic.other_fields(src, ParseResult())) == generic.MAX_OTHER


def test_generic_capture_on_csv_and_xlsx_header_rows():
    csv = ("Statement of Account\nCustomer ID,C-88231\nBranch:,Pune Camp\nReport generated: 01/04/2026\nPage,1\n"
           "Date,Description,Debit,Credit,Balance\n01/04/2025,NEFT CR ACME,,1000.00,1000.00\n"
           "02/04/2025,ATM,500.00,,500.00\n").encode()
    res = registry.parse("bank_statement", "stmt.csv", "text/csv", csv)
    other = _other(res)
    assert {k: f.value for k, f in other.items() if k != "other.report_generated"} == {
        "other.customer_id": "C-88231", "other.branch": "Pune Camp"}
    assert other["other.report_generated"].value.isoformat() == "2026-04-01"
    assert all(f.snippet.startswith("[row ") and f.page_no is None and not f.critical for f in other.values())

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Stmt"
    for row in (["Customer ID", "C-88231"], ["Relationship Manager", "Asha Rao"], ["Credit Limit", "5,00,000.00"],
                [], ["Date", "Description", "Debit", "Credit", "Balance"], ["01/04/2025", "NEFT", None, 1000, 1000]):
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    src = Source("stmt.xlsx", None, buf.getvalue())
    other = _other(generic.other_fields(src, ParseResult()))
    assert {k: f.value for k, f in other.items()} == {"other.customer_id": "C-88231",
                                                      "other.relationship_manager": "Asha Rao",
                                                      "other.credit_limit": 50000000}
    assert other["other.credit_limit"].snippet.startswith("[Stmt!B3]")


def test_slug():
    assert generic.slug("Name of the Employer (as per PAN)") == "name_of_the_employer_as_per_pan"
    assert len(generic.slug("x" * 200)) == 60


# ---------------------------------------------------------------- pipeline: routing, gate, completeness, export

def test_pipeline_other_and_part_b_fields_never_reviewed_and_never_gate(app, form16, monkeypatch):
    from taxai.db import tenant_session
    from taxai.integrations import taxexport
    from taxai.models import Engagement
    from taxai.workpapers import completeness, inputs, service

    # even at a confidence that would send any other non-critical value to review, `other.*` stays automatic
    monkeypatch.setattr(generic, "CONF_OTHER", 0.1)
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    r = a.post(f"/v1/engagements/{eid}/documents", files=[("files", (form16.filename, form16.data, form16.mime))])
    assert r.status_code == 200 and r.json()["results"][0]["ok"], r.text
    did = r.json()["results"][0]["document"]["id"]
    fields = {f["field_key"]: f for f in a.get(f"/v1/documents/{did}/fields").json()}
    for key in ("salary_17_1", "deduction_80c", "health_education_cess", "tax_regime"):
        assert fields[key]["status"] == "auto" and not fields[key]["critical"], key
        assert fields[key]["page_no"] == 2 and fields[key]["bbox"]
    assert fields["deduction_80d"]["value_paise"] == form16.truth["fields"]["deduction_80d"]
    other = {k: f for k, f in fields.items() if k.startswith("other.")}
    assert set(form16.truth["other_fields"]) <= set(other)
    assert all(f["status"] == "auto" and not f["critical"] and f["page_no"] for f in other.values())
    assert other["other.place"]["confidence"] == pytest.approx(0.1)
    queue = a.get(f"/v1/engagements/{eid}/review-queue").json()
    part_b = {k for k, _ in PART_B}
    assert not [q for q in queue if q["field_key"].startswith("other.") or q["field_key"] in part_b]

    with tenant_session(uuid.UUID(a.firm_id)) as db:
        eng = db.get(Engagement, uuid.UUID(eid))
        snap = inputs.load(db, eng)
        assert any(f["field_key"].startswith("other.") for f in snap["fields"])
        assert not [x for x in service.gate(snap) if "'other." in x]
        # completeness: `other.*` rows never move the review ratio, even when typed fields await review
        typed_only = {**snap, "fields": [f for f in snap["fields"] if not f["field_key"].startswith("other.")]}
        for s in (snap, typed_only):
            next(f for f in s["fields"] if f["field_key"] == "employer_name")["status"] = "needs_review"
        assert completeness.score(snap) == completeness.score(typed_only)
        col = taxexport.collect(db, eng)
        assert not [x for x in col.rejects if str(x.get("field_key", "")).startswith("other.")]
        assert not [x for x in col.items if any(str(s.get("field_id")) in {f["id"] for f in snap["fields"]
                                                                          if f["field_key"].startswith("other.")}
                                                for s in x["sources"])]


def test_evals_ignore_other_fields(form16):
    from taxai.evals import harness
    from taxai.evals.gold import GoldDoc
    gd = GoldDoc(form16.filename, form16.data, "form16", "en",
                 {k: v for k, v in form16.truth["fields"].items() if isinstance(v, (str, int))}, None)
    out = harness.evaluate_doc(gd)
    assert out["predicted_type"] == "form16"
    assert all(c for c in out["citations"]) and not any(out["hallucinated"])
    assert all(r["correct"] for r in out["fields"]), out["fields"]
    typed = {f.field_key for f in _parse(form16).fields if f.value is not None and not f.field_key.startswith("other.")}
    assert out["predicted_count"] == len(typed)  # `other.*` captures are neither scored nor cited


# ---------------------------------------------------------------- workpaper DSL

def _tpl(keys):
    return {"code": "f16_detail", "version": "1.0.0", "name": "Form 16 detail", "sheets": [{"name": "Form 16", "blocks": [
        {"type": "schedule", "id": "f16", "title": "Form 16", "source": "fields", "filter": {"field_key": keys},
         "columns": [{"key": "doc", "header": "Document", "field": "document"},
                     {"key": "amt", "header": "Amount", "field": "value_paise", "money": True, "total": True}]}]}]}


def test_dsl_accepts_part_b_keys_and_other_keys_only_when_present():
    from taxai.workpapers import dsl
    keys = [k for k, _ in PART_B] + ["tax_regime"]
    assert set(keys) <= dsl.FIELD_KEYS
    assert dsl.validate(_tpl(keys), compile_check=False)["ok"]
    r = dsl.validate(_tpl(["gross_salary", "other.place"]), compile_check=False)
    assert not r["ok"] and not r["checks"]["fields_exist"]
    assert dsl.validate(_tpl(["gross_salary", "other.place"]), {"other.place"}, compile_check=False)["ok"]
