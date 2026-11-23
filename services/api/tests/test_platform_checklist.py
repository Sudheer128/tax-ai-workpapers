"""PLATFORM checklist: F-007 smart missing-document checklist, F-062 public checklist tool."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from helpers import invite, new_engagement, new_firm
from test_platform_support import classify_by_filename, csv, tsession, upload


def _items(actor, eid):
    r = actor.get(f"/v1/engagements/{eid}/checklist")
    assert r.status_code == 200, r.text
    return {i["code"]: i for i in r.json()}


def test_F007_templates_versioned_by_type_year_and_law():
    from taxai.checklist.templates import TEMPLATE_VERSION, for_engagement
    sal = for_engagement("income_tax", "2025-26", "ITA1961")
    assert {"form16", "form26as", "ais", "bank_statement"} <= {i["code"] for i in sal if i["required"]}
    assert all(i["template_version"] == TEMPLATE_VERSION for i in sal)
    assert sal[0]["template_code"] == "IN-CHK-INCOME-TAX-SALARIED-ITA1961-FY2025-26"
    new_act = {i["code"]: i for i in for_engagement("income_tax", "2026-27", "ITA2025")}
    assert "Form 168" in new_act["form26as"]["label"] and "tax year" in new_act["bank_statement"]["label"]
    biz = {i["code"] for i in for_engagement("income_tax_business", "2025-26", "ITA1961") if i["required"]}
    assert {"ledger", "sales_register", "purchase_register"} <= biz and "form16" not in biz
    assert {i["code"] for i in for_engagement("gst", "2025-26", "ITA1961") if i["required"]} == \
        {"gstr2b", "purchase_register", "sales_register"}
    assert "form26as" in {i["code"] for i in for_engagement("tds", "2025-26", "ITA1961")}
    with pytest.raises(ValueError):
        for_engagement("income_tax", "2025-26", "ITA2025")  # wrong law for the year
    with pytest.raises(ValueError):
        for_engagement("nonsense", "2025-26", "ITA1961")
    # every code is a canonical doc_type, so documents can satisfy items automatically
    canonical = {"bank_statement", "ledger", "form16", "ais", "tis", "form26as", "gstr2b", "purchase_register", "invoice",
                 "sales_register", "salary_slip", "capital_gains", "rent_receipt", "investment_proof", "other"}
    for t in ("income_tax", "income_tax_business", "gst", "tds", "audit"):
        assert {i["code"] for i in for_engagement(t, "2025-26", "ITA1961")} <= canonical


def test_F007_engagement_created_seeds_checklist(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    items = _items(a, eid)
    assert {"form16", "form26as", "ais", "bank_statement"} <= set(items)
    assert all(i["status"] == "missing" for i in items.values())
    assert {i["template_version"] for i in items.values()} == {"2026.1"}
    # business client -> business template
    cl = a.post("/v1/clients", json={"name": "Shop LLP", "client_type": "llp"}).json()
    e2 = a.post("/v1/engagements", json={"client_id": cl["id"], "name": "ITR", "financial_year": "2025-26"}).json()
    assert "ledger" in _items(a, e2["id"]) and "form16" not in _items(a, e2["id"])
    # idempotent reseed
    assert len(a.post(f"/v1/engagements/{eid}/checklist/seed").json()) == len(items)


def test_F007_missing_vs_waived_vs_received(app, monkeypatch):
    classify_by_filename(monkeypatch)
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    up = upload(a, eid, [("form16_employer.csv", csv("f16")), ("bank_statement_hdfc.csv", csv("bank")),
                         ("unknown_scan.csv", csv("x"))]).json()["results"]
    assert all(x["ok"] for x in up)
    items = _items(a, eid)
    assert items["form16"]["status"] == "received" and items["form16"]["document_id"] == up[0]["document"]["id"]
    assert items["bank_statement"]["status"] == "received"
    assert items["form26as"]["status"] == "missing" and items["ais"]["status"] == "missing"
    # waiving needs a reason
    r = a.patch(f"/v1/checklist/{items['tis']['id']}", json={"status": "waived"})
    assert r.status_code == 422
    r = a.patch(f"/v1/checklist/{items['tis']['id']}", json={"status": "waived", "waived_reason": "Client has no TIS"})
    assert r.status_code == 200 and r.json()["status"] == "waived" and r.json()["waived_reason"] == "Client has no TIS"
    # a document arriving later turns a waived item into received
    r = a.patch(f"/v1/checklist/{items['ais']['id']}", json={"status": "waived", "waived_reason": "not yet issued"})
    upload(a, eid, [("ais_2025.csv", csv("ais"))])
    items = _items(a, eid)
    assert items["ais"]["status"] == "received" and items["ais"]["waived_reason"] is None
    assert items["tis"]["status"] == "waived"
    s = a.get(f"/v1/engagements/{eid}/checklist/summary").json()
    assert s["received"] == 3 and s["waived"] == 1 and s["missing"] == len(items) - 4
    assert s["required_missing"] == 1  # form26as
    # a received item whose document is rejected goes back to missing
    with tsession(a.firm_id) as db:
        db.execute(text("update documents set status='rejected' where id = :d"), {"d": up[0]["document"]["id"]})
    assert _items(a, eid)["form16"]["status"] == "missing"
    # manual receipt (paper copy) is kept
    r = a.patch(f"/v1/checklist/{items['form26as']['id']}", json={"status": "received"})
    assert _items(a, eid)["form26as"]["status"] == "received"
    audit = a.get("/v1/audit", params={"entity_type": "checklist_item"}).json()
    assert any(e["action"] == "checklist.item_updated" and e["after"]["status"] == "waived" for e in audit)


def test_F007_custom_items_and_client_visibility(app):
    a = new_firm(app)
    e = new_engagement(a)
    eid = e["engagement"]["id"]
    r = a.post(f"/v1/engagements/{eid}/checklist", json={"code": "other", "label": "Home loan certificate", "required": False})
    assert r.status_code == 201
    hidden = _items(a, eid)["salary_slip"]
    a.patch(f"/v1/checklist/{hidden['id']}", json={"visible_to_client": False})
    cl = invite(app, a, "client", client_id=e["client"]["id"])
    codes = {i["code"] for i in cl.get(f"/v1/engagements/{eid}/checklist").json()}
    assert "salary_slip" not in codes and "other" in codes
    assert cl.patch(f"/v1/checklist/{hidden['id']}", json={"status": "received"}).status_code == 403
    other = new_firm(app, "Other")
    assert other.get(f"/v1/engagements/{eid}/checklist").status_code == 404
    assert other.patch(f"/v1/checklist/{hidden['id']}", json={"status": "received"}).status_code == 404


def test_F062_public_checklist_tool_no_auth_versioned(app):
    http = TestClient(app)
    idx = http.get("/v1/public/tools/checklist").json()
    assert "income_tax_salaried" in idx["supported_types"]
    r = http.get("/v1/public/tools/checklist", params={"type": "income_tax_salaried", "fy": "2025-26"})
    assert r.status_code == 200
    body = r.json()
    assert body["tax_law"] == "ITA1961" and body["template_version"] == "2026.1" and body["template_code"]
    assert {"form16", "form26as", "ais"} <= {i["code"] for i in body["items"] if i["required"]}
    assert "/demo" in body["cta"]["demo_url"] and "Not tax advice" in body["disclaimer"]
    new = http.get("/v1/public/tools/checklist", params={"type": "income_tax", "fy": "2026-27"}).json()
    assert new["tax_law"] == "ITA2025" and new["period_label"] == "tax year"
    assert any("Form 168" in i["label"] for i in new["items"])
    # same answer as the engine used for engagements (single source of truth)
    from taxai.checklist.templates import for_engagement
    assert [i["code"] for i in body["items"]] == [i["code"] for i in for_engagement("income_tax", "2025-26")]
    assert http.get("/v1/public/tools/checklist", params={"type": "gst", "fy": "2025-27"}).status_code == 422
    assert http.get("/v1/public/tools/checklist", params={"type": "crypto", "fy": "2025-26"}).status_code == 422
