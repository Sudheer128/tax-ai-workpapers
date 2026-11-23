"""F-037 deterministic tax calculator + planning scenarios.

Test vectors were computed by hand from the draft rate file (DRAFT - SME must approve, R-01).
Amounts are rupees in the table and converted to paise.
"""
import pytest

from helpers import new_engagement, new_firm
from test_ai_fixtures import seed_document, seed_field
from taxai.ai import gateway
from taxai.ai.gateway import AIResult
from taxai.taxcalc import TaxCalcError, compute, rates, round_to_ten_rupees

R = 100  # paise per rupee

VECTORS = [
    # id, year, regime, income {head: rupees}, deductions {key: rupees}, kwargs, expected (taxable, slab, rebate, surcharge, cess, total)
    ("V1 new FY25-26 12L after SD: full rebate", "2025-26", "new", {"salary": 1275000}, {}, {},
     (1200000, 60000, 60000, 0, 0, 0)),
    ("V2 new FY25-26 13L", "2025-26", "new", {"salary": 1375000}, {}, {}, (1300000, 75000, 0, 0, 3000, 78000)),
    ("V3 new FY25-26 87A marginal relief", "2025-26", "new", {"salary": 1285000}, {}, {},
     (1210000, 61500, 51500, 0, 400, 10400)),
    ("V4 new FY24-25 7L: full rebate", "2024-25", "new", {"salary": 775000}, {}, {}, (700000, 20000, 20000, 0, 0, 0)),
    ("V4b new FY24-25 87A marginal relief", "2024-25", "new", {"salary": 785000}, {}, {},
     (710000, 21000, 11000, 0, 400, 10400)),
    ("V5 new FY24-25 10L", "2024-25", "new", {"salary": 1075000}, {}, {}, (1000000, 50000, 0, 0, 2000, 52000)),
    ("V6 old FY24-25 80C capped", "2024-25", "old", {"salary": 1000000}, {"80C": 200000}, {},
     (800000, 72500, 0, 0, 2900, 75400)),
    ("V7 old FY25-26 5L: rebate 12,500", "2025-26", "old", {"salary": 550000}, {}, {}, (500000, 12500, 12500, 0, 0, 0)),
    ("V8 new FY25-26 51L surcharge marginal relief", "2025-26", "new", {"other_sources": 5100000}, {}, {},
     (5100000, 1110000, 0, 70000, 47200, 1227200)),
    ("V9 new FY25-26 60L surcharge 10%", "2025-26", "new", {"other_sources": 6000000}, {}, {},
     (6000000, 1380000, 0, 138000, 60720, 1578720)),
    ("V10 old FY24-25 6Cr surcharge 37%", "2024-25", "old", {"other_sources": 60000000}, {}, {},
     (60000000, 17812500, 0, 6590625, 976125, 25379250)),
    ("V11 new FY25-26 6Cr surcharge capped 25%", "2025-26", "new", {"other_sources": 60000000}, {}, {},
     (60000000, 17580000, 0, 4395000, 879000, 22854000)),
    ("V12 old senior FY25-26 6L", "2025-26", "old", {"other_sources": 600000}, {}, {"age_category": "60_to_80"},
     (600000, 30000, 0, 0, 1200, 31200)),
    ("V13 non-resident gets no 87A rebate", "2025-26", "new", {"salary": 1275000}, {}, {"resident": False},
     (1200000, 60000, 0, 0, 2400, 62400)),
    ("V14 new regime ignores 80C", "2025-26", "new", {"salary": 1375000}, {"80C": 150000}, {},
     (1300000, 75000, 0, 0, 3000, 78000)),
]


@pytest.mark.parametrize("vid,year,regime,income,ded,kw,exp", VECTORS, ids=[v[0] for v in VECTORS])
def test_F037_hand_computed_vectors(vid, year, regime, income, ded, kw, exp):
    r = compute(year, regime, {k: v * R for k, v in income.items()}, {k: v * R for k, v in ded.items()}, **kw)
    got = (r.taxable_income_paise, r.slab_tax_paise, r.rebate_87a_paise, r.surcharge_paise, r.cess_paise,
           r.total_tax_paise)
    assert got == tuple(x * R for x in exp)
    assert all(isinstance(v, int) for v in got)


def test_F037_surcharge_marginal_relief_amount_and_ignored_deductions():
    r = compute("2025-26", "new", {"other_sources": 5100000 * R})
    assert r.surcharge_marginal_relief_paise == 41000 * R
    r = compute("2025-26", "new", {"salary": 1375000 * R}, {"80C": 150000 * R})
    assert r.deductions_ignored == {"80C": "not allowed under the new regime"} and r.deductions_allowed_paise == {}
    r = compute("2025-26", "old", {"salary": 1000000 * R, "other_sources": 20000 * R},
                {"80D_self": 40000 * R, "80TTA": 15000 * R}, age_category="60_to_80")
    assert r.deductions_allowed_paise == {"80D_self": 40000 * R}  # 50,000 cap for seniors
    assert "80TTA" in r.deductions_ignored  # 80TTA modelled for below-60 only
    r = compute("2025-26", "old", {"salary": 1000000 * R}, {"80D_self": 40000 * R})
    assert r.deductions_allowed_paise == {"80D_self": 25000 * R}


def test_F037_rounding_288A_and_288B():
    assert round_to_ten_rupees(1300004 * R + 99) == 1300000 * R
    assert round_to_ten_rupees(1300005 * R) == 1300010 * R
    r = compute("2025-26", "new", {"salary": 1375006 * R})
    # taxable 13,00,006 -> 13,00,010; slab 75,001.50; cess 3,000.06; payable 78,001.56 -> 78,000
    assert r.taxable_income_paise == 1300010 * R and r.slab_tax_paise == 7500150
    assert r.cess_paise == 300006 and r.total_tax_paise == 78000 * R


def test_F037_assumptions_formulas_limitations_visible_and_rates_are_draft():
    r = compute("2025-26", "old", {"salary": 1000000 * R}, {"80C": 200000 * R})
    d = r.to_dict()
    assert any("Standard deduction" in s for s in d["steps"]) and any("288B" in s for s in d["steps"])
    assert any("Cess" in s for s in d["steps"]) and d["assumptions"] and d["limitations"]
    assert rates()["status"] == "draft – SME approval required" and d["rates_status"] == rates()["status"]
    assert any("Not filing advice" in x for x in d["limitations"])


@pytest.mark.parametrize("args", [
    ("2023-24", "new", {"salary": 1}), ("2025-26", "middle", {"salary": 1}),
    ("2025-26", "new", {"capital_gains": 100}), ("2025-26", "new", {"salary": -5}),
])
def test_F037_unsupported_inputs_rejected(args):
    with pytest.raises(TaxCalcError):
        compute(*args)


# ---------------------------------------------------------------- scenarios endpoint

def _eng(app, fy="2025-26"):
    a = new_firm(app)
    eid = new_engagement(a, fy=fy)["engagement"]["id"]
    return a, eid


def test_F037_scenario_uses_verified_figures_and_assumptions_with_provenance(app):
    a, eid = _eng(app)
    doc = seed_document(a, eid, "form16.pdf", ["Gross salary 13,75,000.00"])
    fid = seed_field(a, doc, "gross_salary", value_paise=1375000 * R, status="confirmed")
    seed_field(a, doc, "deduction_80c", value_paise=999999 * R, status="needs_review")  # unverified: ignored
    r = a.post(f"/v1/engagements/{eid}/scenarios", json={"assumptions": {"deductions": {"80C": 150000 * R}}})
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["results"]["old"]["total_tax_paise"] == 171600 * R
    assert b["results"]["new"]["total_tax_paise"] == 78000 * R
    assert b["lower_regime"] == "new" and b["difference_paise"] == 93600 * R
    inputs = {i["input"]: i for i in b["inputs"]}
    assert inputs["income.salary"]["source"] == "verified_field" and inputs["income.salary"]["sources"][0]["field_id"] == fid
    assert inputs["deductions.80C"]["source"] == "assumption" and inputs["deductions.80C"]["value_paise"] == 150000 * R
    assert b["formulas"]["old"] and b["formulas"]["new"] and b["limitations"] and b["assumptions"]
    assert b["rates"]["status"] == "draft – SME approval required"
    assert "Not filing advice" in b["disclaimer"] and b["not_filing_advice"] is True
    ex = b["explanation"]
    assert ex["draft"] is True and ex["source"] == "ai" and "78,000.00" in ex["text"]


def test_F037_llm_only_explains_invented_numbers_fall_back_to_rules(app, monkeypatch):
    a, eid = _eng(app)
    monkeypatch.setitem(gateway._offline, "scenario_explain", lambda **kw: AIResult(
        data={"explanation": "You will save 1,00,000.00 by switching."}))
    b = a.post(f"/v1/engagements/{eid}/scenarios", json={"assumptions": {"income": {"salary": 1375000 * R}}}).json()
    assert b["explanation"]["source"] == "rule" and "1,00,000.00" not in b["explanation"]["text"]
    assert "78,000.00" in b["explanation"]["text"]


def test_F037_scenario_rejects_unsupported_year_and_missing_income(app):
    a, eid = _eng(app, fy="2023-24")
    assert a.post(f"/v1/engagements/{eid}/scenarios", json={"assumptions": {"income": {"salary": 100}}}).status_code == 422
    a, eid = _eng(app)
    assert a.post(f"/v1/engagements/{eid}/scenarios", json={}).status_code == 422
    assert a.get("/v1/taxcalc/rates").json()["supported_years"] == ["2024-25", "2025-26"]
