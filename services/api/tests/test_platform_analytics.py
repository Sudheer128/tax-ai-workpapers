"""PLATFORM analytics: F-064 privacy-safe funnel with opt-out, KPIs endpoint."""
import json
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import text

from helpers import invite, new_engagement, new_firm
from test_platform_support import csv, install_fakes, tsession, upload


def _events(where: str, **params):
    from taxai.db import new_session
    db = new_session()
    try:
        return [dict(r._mapping) for r in db.execute(text(f"select event, props, firm_id, anon_id from analytics_events where {where}"), params)]
    finally:
        db.close()


def test_F064_only_allowlisted_privacy_safe_events(app):
    http = TestClient(app)
    anon = f"anon-{uuid.uuid4().hex[:12]}"
    assert http.post("/v1/analytics/events", json={"event": "pan_entered", "anon_id": anon}).status_code == 422
    r = http.post("/v1/analytics/events", json={"event": "landing_viewed", "anon_id": anon, "props": {
        "utm_source": "google", "screen": "home", "doc_count": 3,
        "email": "ravi@example.com",                # key not allowlisted
        "source": "ABCPK1234F",                     # PAN-like value
        "kind": "ravi@example.com",                 # email value
        "plan": "9876543210",                       # phone / number-like
        "status": "Ravi Kumar paid rent",           # free text
        "page_count": 123456789012,                 # account-number-sized integer
    }})
    assert r.status_code == 202 and r.json()["accepted"] is True
    assert set(r.json()["dropped_props"]) == {"email", "source", "kind", "plan", "status", "page_count"}
    stored = _events("anon_id = :a", a=anon)
    assert stored == [{"event": "landing_viewed", "props": {"utm_source": "google", "screen": "home", "doc_count": 3},
                       "firm_id": None, "anon_id": anon}]


def test_F064_opt_out_respected(app):
    http = TestClient(app)
    anon = f"anon-{uuid.uuid4().hex[:12]}"
    assert http.post("/v1/analytics/events", json={"event": "landing_viewed", "anon_id": anon},
                     headers={"DNT": "1"}).json() == {"accepted": False, "reason": "opted_out"}
    assert http.post("/v1/analytics/events", json={"event": "landing_viewed", "anon_id": anon},
                     headers={"Sec-GPC": "1"}).json()["accepted"] is False
    assert http.post("/v1/analytics/events", json={"event": "landing_viewed", "anon_id": anon, "opt_out": True}).json()["accepted"] is False
    assert _events("anon_id = :a", a=anon) == []
    # firm-level opt-out also stops server-side events
    a = new_firm(app)
    assert invite(app, a, "preparer").put("/v1/analytics/consent", json={"opt_out": True}).status_code == 403
    assert a.put("/v1/analytics/consent", json={"opt_out": True}).json() == {"opt_out": True}
    new_engagement(a)
    assert a.post("/v1/analytics/events", json={"event": "review_opened"}).json()["accepted"] is False
    assert _events("firm_id = :f", f=a.firm_id) == []
    a.put("/v1/analytics/consent", json={"opt_out": False})
    a.post("/v1/analytics/events", json={"event": "review_opened"})
    assert [e["event"] for e in _events("firm_id = :f", f=a.firm_id)] == ["review_opened"]


def test_F064_server_events_carry_no_content(app):
    a = new_firm(app)
    e = new_engagement(a, client_name="Ravi Kumar")
    upload(a, e["engagement"]["id"], [("Ravi_Kumar_ABCPK1234F_statement.csv", csv("secret"))])
    evs = _events("firm_id = :f", f=a.firm_id)
    assert {x["event"] for x in evs} >= {"engagement_created", "document_processed"}
    blob = json.dumps(evs, default=str)
    for s in ("Ravi", "ABCPK1234F", "statement", e["engagement"]["id"], e["client"]["id"]):
        assert s not in blob


def _insert(firm_id, anon, event, at):
    from taxai.db import new_session
    db = new_session()
    db.begin()
    db.execute(text("insert into analytics_events (firm_id, anon_id, event, props, at) values (:f, :a, :e, '{}', :t)"),
               {"f": firm_id, "a": anon, "e": event, "t": at})
    db.commit()
    db.close()


def test_F064_funnel_sample_upload_review_export_return(app):
    a = new_firm(app)
    now = datetime.now(timezone.utc)
    # firm-scoped funnel for one actor that goes all the way and comes back 2 days later
    for ev, h in [("demo_started", 72), ("upload_completed", 71), ("review_opened", 70), ("export_downloaded", 69),
                  ("session_started", 10)]:
        _insert(a.firm_id, None, ev, now - timedelta(hours=h))
    steps = {s["step"]: s["actors"] for s in a.get("/v1/analytics/funnel").json()["steps"]}
    assert steps == {"sample": 1, "upload": 1, "review": 1, "export": 1, "return": 1}
    # product funnel (operators): ordering is enforced; skipping a step does not count later steps
    from taxai.analytics.kpis import funnel
    from taxai.db import new_session
    db = new_session()
    before = {s["step"]: s["actors"] for s in funnel(db, 30)["steps"]}
    db.close()
    x, y = f"anon-{uuid.uuid4().hex[:10]}", f"anon-{uuid.uuid4().hex[:10]}"
    for ev, h in [("sample_workbook_downloaded", 5), ("upload_completed", 4)]:
        _insert(None, x, ev, now - timedelta(hours=h))
    for ev, h in [("upload_completed", 5), ("export_downloaded", 4)]:  # never did the sample step
        _insert(None, y, ev, now - timedelta(hours=h))
    db = new_session()
    after = {s["step"]: s["actors"] for s in funnel(db, 30)["steps"]}
    db.close()
    assert {k: after[k] - before[k] for k in after} == {"sample": 1, "upload": 1, "review": 0, "export": 0, "return": 0}
    assert a.get("/v1/analytics/funnel", params={"scope": "product"}).status_code == 403


def test_kpis_endpoint_firm_metrics(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    e2 = new_engagement(a, client_name="Second")["engagement"]["id"]
    doc = upload(a, eid, [("bank.csv", csv("k"))]).json()["results"][0]["document"]["id"]
    with tsession(a.firm_id) as db:
        db.execute(text("update documents set created_at = now() - interval '120 seconds' where id = :d"), {"d": doc})
        for i, (page, bbox) in enumerate([(1, "[1,2,3,4]"), (1, "[1,2,3,4]"), (1, "[1,2,3,4]"), (None, None)]):
            db.execute(text("insert into transactions (id, firm_id, engagement_id, document_id, source_kind, row_index, amount_paise, direction, description, extra, page_no, bbox, parser_version, superseded) "
                            "values (gen_random_uuid(), :f, :e, :d, 'bank', :i, 1000, 'cr', 'x', '{}', :p, cast(:b as jsonb), 'p', false)"),
                       {"f": a.firm_id, "e": eid, "d": doc, "i": i, "p": page, "b": bbox})
        db.execute(text("insert into workpapers (id, firm_id, engagement_id, template_code, template_version, version, status, manifest, created_at) "
                        "values (gen_random_uuid(), :f, :e, 't', '1', 1, 'draft', :m, now())"),
                   {"f": a.firm_id, "e": eid, "m": json.dumps({"totals": {"bank": {"dr_paise": 0, "cr_paise": 4000}}})})
        db.execute(text("insert into workpapers (id, firm_id, engagement_id, template_code, template_version, version, status, manifest, created_at) "
                        "values (gen_random_uuid(), :f, :e, 't', '1', 2, 'draft', :m, now())"),
                   {"f": a.firm_id, "e": eid, "m": json.dumps({"totals": {"bank": {"dr_paise": 0, "cr_paise": 3999}}})})
        db.execute(text("insert into usage_events (firm_id, kind, quantity, cost_micros, credits, ref, at) "
                        "values (:f, 'ai_call', 1, 9000, 0, cast(:r as jsonb), now())"),
                   {"f": a.firm_id, "r": json.dumps({"document_id": doc})})
    assert invite(app, a, "preparer").get("/v1/kpis").status_code == 403
    k = a.get("/v1/kpis").json()
    f = k["firm"]
    assert 100 <= f["time_to_first_workpaper"]["value"] <= 200 and f["time_to_first_workpaper"]["target"] == "< 180"
    assert f["evidence_coverage"]["value"] == 75.0 and f["evidence_coverage"]["n"] == 4
    assert f["mismatched_total_rate"]["value"] == 50.0 and f["mismatched_total_rate"]["mismatched"] == 1
    assert f["repeat_use_30d"]["repeat"] is True
    assert f["cost_per_successful_document"]["value"] == 9000.0 and f["cost_per_successful_document"]["p50"] == 9000.0
    assert "product" not in k and "critical_field_precision" in k["not_computed"]


def test_kpis_product_metrics_for_operators(app, monkeypatch):
    install_fakes(monkeypatch)
    op = new_firm(app)
    monkeypatch.setenv("TAXAI_PLATFORM_OPERATOR_EMAILS", op.email)
    before = op.get("/v1/kpis").json()["product"]
    http = TestClient(app)
    # one organic visitor completes the demo, one paid visitor only starts it
    out = http.post("/v1/demo/start", json={"anon_id": f"org-{uuid.uuid4().hex[:10]}", "utm_medium": "organic"}).json()
    h = {"Authorization": f"Bearer {out['token']}"}
    http.post(f"/v1/demo/{out['engagement_id']}/run-sample", headers=h)
    assert http.get(f"/v1/demo/{out['engagement_id']}/download", headers=h).status_code == 200
    TestClient(app).post("/v1/demo/start", json={"anon_id": f"paid-{uuid.uuid4().hex[:10]}", "utm_medium": "cpc"})
    after = op.get("/v1/kpis").json()["product"]
    assert after["activation"]["n"] - before["activation"]["n"] == 2
    assert after["activation"]["activated"] - before["activation"]["activated"] == 1
    assert after["qualified_organic_trials"]["value"] - before["qualified_organic_trials"]["value"] == 1
    assert after["time_to_first_workpaper_demo"]["n"] > before["time_to_first_workpaper_demo"]["n"]
    assert op.get("/v1/analytics/funnel", params={"scope": "product"}).status_code == 200
