"""PLATFORM client portal (F-006) and redacted share links (F-060)."""
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text

from helpers import invite, new_engagement, new_firm
from test_platform_support import classify_by_filename, csv, tsession


def _items(actor, eid):
    return {i["code"]: i for i in actor.get(f"/v1/engagements/{eid}/checklist").json()}


# ---------------------------------------------------------------- F-006 portal

def test_F006_client_sees_only_authorized_requests_and_own_documents(app, monkeypatch):
    classify_by_filename(monkeypatch)
    admin = new_firm(app)
    mine, theirs = new_engagement(admin, client_name="Asha"), new_engagement(admin, client_name="Bala")
    eid, oid = mine["engagement"]["id"], theirs["engagement"]["id"]
    asha = invite(app, admin, "client", client_id=mine["client"]["id"])
    bala = invite(app, admin, "client", client_id=theirs["client"]["id"])
    items = _items(admin, eid)
    r = admin.post("/v1/portal/requests", json={"engagement_id": eid, "title": "FY 2025-26 documents",
                                                 "checklist_item_ids": [items["form16"]["id"], items["ais"]["id"]]})
    assert r.status_code == 201, r.text
    req = r.json()
    assert {i["code"] for i in req["items"]} == {"form16", "ais"} and req["status"] == "open"
    # an email draft for the client is waiting for approval, nothing sent
    assert len(req["outbox_drafts"]) == 1
    ob = admin.get("/v1/outbox", params={"status": "draft"}).json()
    assert ob[0]["recipient"] == asha.email and "Form 16" in ob[0]["body"]
    # the link must point at a real web route (apps/web/src/app/app/portal/page.tsx)
    assert "/app/portal" in ob[0]["body"] and "/portal/requests/" not in ob[0]["body"]
    assert (Path(__file__).resolve().parents[3] / "apps/web/src/app/app/portal/page.tsx").exists()
    other_req = admin.post("/v1/portal/requests", json={"engagement_id": oid, "title": "Bala docs",
                                                         "checklist_item_ids": [_items(admin, oid)["form16"]["id"]]}).json()
    # visibility
    assert [x["id"] for x in asha.get("/v1/portal/requests").json()] == [req["id"]]
    assert [x["id"] for x in bala.get("/v1/portal/requests").json()] == [other_req["id"]]
    assert bala.get(f"/v1/portal/requests/{req['id']}").status_code == 404
    assert bala.post(f"/v1/portal/requests/{req['id']}/upload",
                     files=[("files", ("x.csv", csv(), "text/csv"))]).status_code == 404
    assert len(admin.get("/v1/portal/requests").json()) == 2
    # client uploads through the shared intake with source=portal, against a checklist item
    up = asha.post(f"/v1/portal/requests/{req['id']}/upload", data={"checklist_item_id": items["form16"]["id"]},
                   files=[("files", ("scan_from_phone.csv", csv("f16"), "text/csv"))])
    assert up.status_code == 200, up.text
    res = up.json()["results"][0]
    assert res["ok"] and "sha256" not in res["document"]  # minimal view for clients
    doc = admin.get(f"/v1/documents/{res['document']['id']}").json()
    assert doc["source"] == "portal" and doc["engagement_id"] == eid
    # item received via explicit link even though the filename says nothing about the type
    assert _items(admin, eid)["form16"]["status"] == "received"
    detail = asha.get(f"/v1/portal/requests/{req['id']}").json()
    assert [d["id"] for d in detail["documents"]] == [res["document"]["id"]]
    assert detail["status"] == "open"
    asha.post(f"/v1/portal/requests/{req['id']}/upload", files=[("files", ("ais_2025.csv", csv("ais"), "text/csv"))])
    assert asha.get(f"/v1/portal/requests/{req['id']}").json()["status"] == "fulfilled"
    # own documents only
    assert len(asha.get("/v1/portal/documents").json()) == 2 and bala.get("/v1/portal/documents").json() == []
    assert asha.get(f"/v1/engagements/{oid}/documents").status_code == 404
    # clients cannot create or close requests, or upload against items outside the request
    assert asha.post("/v1/portal/requests", json={"engagement_id": eid, "title": "x",
                                                  "checklist_item_ids": [items["tis"]["id"]]}).status_code == 403
    assert asha.post(f"/v1/portal/requests/{req['id']}/upload", data={"checklist_item_id": items["tis"]["id"]},
                     files=[("files", ("x.csv", csv(), "text/csv"))]).status_code == 422
    assert asha.post(f"/v1/portal/requests/{req['id']}/close").status_code == 403
    # items must belong to the engagement
    assert admin.post("/v1/portal/requests", json={"engagement_id": eid, "title": "x",
                                                   "checklist_item_ids": [_items(admin, oid)["tis"]["id"]]}).status_code == 422
    admin.post(f"/v1/portal/requests/{req['id']}/close")
    assert asha.post(f"/v1/portal/requests/{req['id']}/upload",
                     files=[("files", ("y.csv", csv(), "text/csv"))]).status_code == 409


def test_F006_portal_upload_respects_plan_limits(app):
    admin = new_firm(app)
    e = new_engagement(admin)
    eid = e["engagement"]["id"]
    asha = invite(app, admin, "client", client_id=e["client"]["id"])
    req = admin.post("/v1/portal/requests", json={"engagement_id": eid, "title": "Docs", "notify_client": False,
                                                   "checklist_item_ids": [_items(admin, eid)["ais"]["id"]]}).json()
    with tsession(admin.firm_id) as db:
        db.execute(text("insert into usage_events (firm_id, kind, quantity, cost_micros, credits, ref, at) "
                        "values (:f, 'page_processed', 150, 0, 150, '{}', now())"), {"f": admin.firm_id})
    r = asha.post(f"/v1/portal/requests/{req['id']}/upload", files=[("files", ("a.csv", csv(), "text/csv"))])
    assert r.status_code == 402


# ---------------------------------------------------------------- F-060 share links

def _exception(firm_id, eid, reason):
    with tsession(firm_id) as db:
        run = db.execute(text("insert into recon_runs (id, firm_id, engagement_id, kind, rule_pack, engine_version, input_hash, params, summary, status, created_at) "
                              "values (gen_random_uuid(), :f, :e, 'bank_vs_books', 'IN-BANK-1', '1.0', 'h', '{}', '{}', 'done', now()) returning id"),
                         {"f": firm_id, "e": eid}).scalar()
        doc = db.execute(text("insert into documents (id, firm_id, engagement_id, original_filename, storage_key, sha256, mime, size_bytes, source, status, quality_flags, created_at) "
                              "values (gen_random_uuid(), :f, :e, 'Ravi_Kumar_HDFC_50100012345678.pdf', 'k', 'x', 'application/pdf', 1, 'upload', 'ready', '[]', now()) returning id"),
                         {"f": firm_id, "e": eid}).scalar()
        txn = db.execute(text("insert into transactions (id, firm_id, engagement_id, document_id, source_kind, row_index, txn_date, description, amount_paise, direction, extra, parser_version, superseded) "
                              "values (gen_random_uuid(), :f, :e, :d, 'bank', 1, '2025-05-02', 'NEFT RAVI KUMAR ABCPK1234F 50100012345678', 250000, 'dr', '{}', 'p', false) returning id"),
                         {"f": firm_id, "e": eid, "d": doc}).scalar()
        db.execute(text("insert into exceptions (id, firm_id, run_id, engagement_id, stable_key, kind, severity, amount_paise, left_txn_id, candidates, status, reason, ai_explanation, created_at) "
                        "values (gen_random_uuid(), :f, :r, :e, 'stablekey1234567', 'missing_in_books', 'high', 250000, :t, '[]', 'open', :reason, '{\"text\": \"AI says Ravi paid\"}', now())"),
                   {"f": firm_id, "r": run, "e": eid, "t": txn, "reason": reason})


def test_F060_share_link_scoped_redacted_expiring_revocable(app):
    admin = new_firm(app, "Sharma & Associates")
    e = new_engagement(admin, client_name="Ravi Kumar")
    eid = e["engagement"]["id"]
    other = new_engagement(admin, client_name="Other Person")
    _exception(admin.firm_id, eid, "Ravi Kumar says PAN ABCPK1234F paid from a/c 50100012345678")
    _exception(admin.firm_id, other["engagement"]["id"], "unrelated engagement")
    prep = invite(app, admin, "preparer")
    assert prep.post("/v1/share-links", json={"engagement_id": eid}).status_code == 403  # explicit permission
    r = admin.post("/v1/share-links", json={"engagement_id": eid, "expires_hours": 24, "include_reasons": True})
    assert r.status_code == 201
    link = r.json()
    tok = link["token"]
    with tsession(admin.firm_id) as db:  # only the hash is stored
        stored = db.execute(text("select token_hash from share_links where id = :i"), {"i": link["id"]}).scalar()
    assert stored != tok and len(stored) == 64
    anon = TestClient(app)
    v = anon.get(f"/v1/public/share/{tok}")
    assert v.status_code == 200 and "noindex" in v.headers["x-robots-tag"]
    body = v.json()
    assert body["totals"]["exceptions"] == 1  # scoped to one engagement
    ex = body["exceptions"][0]
    assert ex["amount_paise"] == 250000 and ex["kind"] == "missing_in_books" and ex["txn_date"] == "2025-05-02"
    raw = v.text
    for secret in ("ABCPK1234F", "50100012345678", "Ravi", "Kumar", "HDFC", ".pdf", "NEFT", "AI says", "unrelated"):
        assert secret not in raw, secret
    assert "[PAN_" in ex["reason"] and "[ACCOUNT_" in ex["reason"] and "[NAME]" in ex["reason"]
    assert body["shared_by"] == "Sharma & Associates" and body["cta"]["url"]
    # reasons hidden unless opted in
    tok2 = admin.post("/v1/share-links", json={"engagement_id": eid}).json()["token"]
    assert "reason" not in anon.get(f"/v1/public/share/{tok2}").json()["exceptions"][0]
    # views are audited
    assert any(x["action"] == "share_link.viewed" for x in admin.get("/v1/audit", params={"entity_id": link["id"]}).json())
    # revoke
    assert admin.delete(f"/v1/share-links/{link['id']}").json()["active"] is False
    assert anon.get(f"/v1/public/share/{tok}").status_code == 410
    # expiry
    with tsession(admin.firm_id) as db:
        db.execute(text("update share_links set expires_at = now() - interval '1 minute' where token_hash = encode(sha256(:t), 'hex')"),
                   {"t": tok2.encode()})
    assert anon.get(f"/v1/public/share/{tok2}").status_code == 410
    assert anon.get("/v1/public/share/not-a-real-token").status_code == 404
    assert admin.post("/v1/share-links", json={"engagement_id": eid, "expires_hours": 10000}).status_code == 422
    # another firm can neither create links for, nor revoke, this firm's engagement
    b = new_firm(app, "Firm B")
    assert b.post("/v1/share-links", json={"engagement_id": eid}).status_code == 404
    assert b.delete(f"/v1/share-links/{link['id']}").status_code == 404
    assert len(admin.get("/v1/share-links", params={"engagement_id": eid}).json()) == 2
    assert all("token" not in x for x in admin.get("/v1/share-links").json())
