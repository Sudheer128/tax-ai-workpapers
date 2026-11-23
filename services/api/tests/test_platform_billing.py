"""PLATFORM billing: F-055 usage metering, clear limits before upload, Razorpay checkout + webhook."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from helpers import invite, new_engagement, new_firm
from test_platform_support import csv, tsession, upload


def _burn(firm_id, credits):
    with tsession(firm_id) as db:
        db.execute(text("insert into usage_events (firm_id, kind, quantity, cost_micros, credits, ref, at) "
                        "values (:f, 'page_processed', :c, 0, :c, '{}', now())"), {"f": firm_id, "c": credits})


def test_F055_usage_totals_reconcile_with_usage_events(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    first = csv("a")
    res = upload(a, eid, [("a.csv", first), ("b.csv", csv("b"))]).json()["results"]
    with tsession(a.firm_id) as db:  # an AI call metered by the gateway (cost, no credits)
        db.execute(text("insert into usage_events (firm_id, kind, quantity, cost_micros, credits, ref, at) "
                        "values (:f, 'ai_call', 1, 4200, 0, '{\"task\": \"classify\"}', now())"), {"f": a.firm_id})
    u = a.get("/v1/billing/usage").json()
    events = a.get("/v1/billing/usage/events").json()
    assert u["total_credits"] == sum(e["credits"] for e in events) == 4  # 2 docs x (1 doc + 1 page)
    assert u["total_cost_micros"] == sum(e["cost_micros"] for e in events) == 4200
    assert u["by_kind"]["document_processed"] == {"events": 2, "quantity": 2, "credits": 2, "cost_micros": 0, "credit_rate": 1}
    for k, v in u["by_kind"].items():
        assert v["credits"] == sum(e["credits"] for e in events if e["kind"] == k)
        assert v["credits"] == v["quantity"] * v["credit_rate"]
    plan = a.get("/v1/billing/plan").json()
    assert plan["used_credits"] == u["total_credits"] and plan["remaining_credits"] == plan["allowance"] - 4
    # reprocessing a document replaces its usage instead of double-charging
    a.post(f"/v1/documents/{res[0]['document']['id']}/retry")
    assert a.get("/v1/billing/usage").json()["total_credits"] == 4
    # rejected / duplicate files are never charged
    assert upload(a, eid, [("dup.csv", first)]).json()["results"][0]["document"]["status"] == "duplicate"
    with tsession(a.firm_id) as db:  # a rejected document (e.g. failed re-scan) loses its charge
        db.execute(text("update documents set status='rejected' where id = :d"), {"d": res[1]["document"]["id"]})
        from taxai.billing.service import meter_document
        from taxai.models import Document
        meter_document(db, db.get(Document, res[1]["document"]["id"]))
    assert a.get("/v1/billing/usage").json()["total_credits"] == 2
    # other firms' usage never appears
    b = new_firm(app, "Other Co")
    assert b.get("/v1/billing/usage").json()["total_credits"] == 0


def test_F055_clear_limits_before_upload(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    plan = a.get("/v1/billing/plan").json()
    assert plan["plan_code"] == "trial" and plan["remaining_credits"] == 150 and plan["files_you_can_upload"] == 75
    assert plan["credit_rates"]["workpaper_export"] == 5
    _burn(a.firm_id, 147)
    assert a.get("/v1/billing/plan").json()["files_you_can_upload"] == 1
    r = upload(a, eid, [("a.csv", csv()), ("b.csv", csv())])
    assert r.status_code == 402
    assert "need at least 4 credits and 3 remain" in r.json()["detail"]
    assert a.get(f"/v1/engagements/{eid}/documents").json() == []  # refused before anything was stored
    assert upload(a, eid, [("a.csv", csv())]).status_code == 200
    # credit pack grants raise the allowance for the period
    with tsession(a.firm_id) as db:
        from taxai.billing.service import grant
        import uuid
        grant(db, uuid.UUID(a.firm_id), 500, "goodwill", "ticket-1")
        assert grant(db, uuid.UUID(a.firm_id), 500, "goodwill", "ticket-1") is None  # idempotent
    assert a.get("/v1/billing/plan").json()["extra_credits"] == 500


def test_F055_workpaper_export_metered_once_per_version(app):
    import uuid
    from taxai.billing.service import meter_workpaper
    from taxai.models import Workpaper
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    with tsession(a.firm_id) as db:
        wp = Workpaper(firm_id=uuid.UUID(a.firm_id), engagement_id=uuid.UUID(eid), template_code="t", template_version="1")
        db.add(wp)
        db.flush()
        meter_workpaper(db, wp)
        meter_workpaper(db, wp)
        wp.version = 2
        meter_workpaper(db, wp)
    assert a.get("/v1/billing/usage").json()["by_kind"]["workpaper_export"]["credits"] == 10


def test_F055_razorpay_checkout_and_signature_verification(app):
    from taxai.billing.razorpay import Razorpay
    a = new_firm(app)
    prep = invite(app, a, "preparer")
    assert prep.post("/v1/billing/checkout", json={"plan_code": "starter"}).status_code == 403
    assert a.post("/v1/billing/checkout", json={"plan_code": "trial"}).status_code == 422
    assert a.post("/v1/billing/checkout", json={"plan_code": "starter", "pack_code": "pack_500"}).status_code == 422
    co = a.post("/v1/billing/checkout", json={"plan_code": "starter"}).json()
    assert co["amount_paise"] == 299900 and co["order_id"].startswith("order_fake") and co["mode"] == "fake"
    bad = {"razorpay_order_id": co["order_id"], "razorpay_payment_id": "pay_1", "razorpay_signature": "deadbeef"}
    assert a.post("/v1/billing/checkout/verify", json=bad).status_code == 400
    assert a.get("/v1/billing/plan").json()["plan_code"] == "trial"
    good = {**bad, "razorpay_signature": Razorpay().checkout_signature(co["order_id"], "pay_1")}
    r = a.post("/v1/billing/checkout/verify", json=good)
    assert r.status_code == 200 and r.json()["plan_code"] == "starter" and r.json()["monthly_credits"] == 1500


def _webhook(app, body: dict, secret_sig: str | None = None):
    from taxai.billing.razorpay import Razorpay
    raw = json.dumps(body).encode()
    sig = secret_sig if secret_sig is not None else Razorpay().webhook_signature(raw)
    return TestClient(app).post("/v1/billing/webhooks/razorpay", content=raw,
                                headers={"X-Razorpay-Signature": sig, "Content-Type": "application/json"})


def test_F055_razorpay_webhook_signature_and_idempotency(app):
    a = new_firm(app)
    co = a.post("/v1/billing/checkout", json={"pack_code": "pack_500"}).json()
    ev = {"event": "payment.captured", "payload": {"payment": {"entity": {
        "id": "pay_W1", "order_id": co["order_id"], "amount": co["amount_paise"], "notes": {"firm_id": a.firm_id}}}}}
    assert _webhook(app, ev, secret_sig="forged").status_code == 400
    assert a.get("/v1/billing/plan").json()["extra_credits"] == 0
    assert _webhook(app, ev).json()["status"] == "paid"
    assert _webhook(app, ev).status_code == 200  # replay
    assert a.get("/v1/billing/plan").json()["extra_credits"] == 500
    # a tampered amount is recorded and not applied
    co2 = a.post("/v1/billing/checkout", json={"pack_code": "pack_2000"}).json()
    ev2 = {"event": "payment.captured", "payload": {"payment": {"entity": {
        "id": "pay_W2", "order_id": co2["order_id"], "amount": 100, "notes": {"firm_id": a.firm_id}}}}}
    assert _webhook(app, ev2).json()["ok"] is False
    assert a.get("/v1/billing/plan").json()["extra_credits"] == 500


def test_razorpay_live_orders_api_contract():
    from taxai.billing.razorpay import Razorpay, RazorpayError, RazorpaySettings
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, json={"id": "order_LIVE1", "amount": seen["body"]["amount"], "status": "created"})
    rp = Razorpay(RazorpaySettings(mode="live", key_id="rzp_live_k", key_secret="s3cret"), transport=httpx.MockTransport(handler))
    assert rp.create_order(299900, "plan-x", {"firm_id": "f"})["id"] == "order_LIVE1"
    assert seen["url"] == "https://api.razorpay.com/v1/orders" and seen["auth"].startswith("Basic ")
    assert seen["body"] == {"amount": 299900, "currency": "INR", "receipt": "plan-x", "notes": {"firm_id": "f"}}
    with pytest.raises(RazorpayError):
        Razorpay(RazorpaySettings(mode="live"))  # live mode refuses the fake test keys
