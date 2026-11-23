"""PLATFORM collaboration: F-041 tasks/SLA, F-042 comments/mentions, F-043 outbox (sending side), push devices."""
import json
import uuid
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import text

from helpers import invite, make_pdf, new_engagement, new_firm
from test_platform_support import tsession

TOKEN = "ExponentPushToken[abc123XYZ]"


@pytest.fixture
def team(app):
    admin = new_firm(app)
    e = new_engagement(admin)
    prep = invite(app, admin, "preparer")
    rev = invite(app, admin, "reviewer")
    return admin, prep, rev, e


# ---------------------------------------------------------------- F-041 tasks

def test_F041_tasks_assignee_due_dates_and_sla(team):
    admin, prep, rev, e = team
    eid = e["engagement"]["id"]
    today = date.today()
    t1 = admin.post(f"/v1/engagements/{eid}/tasks", json={"title": "Get 26AS", "assignee_id": prep.user_id}).json()
    assert t1["assignee_id"] == prep.user_id and t1["due_date"] == (today + timedelta(days=5)).isoformat()
    assert t1["sla_state"] == "on_track" and t1["overdue"] is False
    late = admin.post(f"/v1/engagements/{eid}/tasks", json={"title": "Old follow-up", "assignee_id": prep.user_id,
                                                           "due_date": (today - timedelta(days=3)).isoformat()}).json()
    assert late["overdue"] is True and late["days_overdue"] == 3 and late["sla_state"] == "overdue"
    mine_rev = admin.post(f"/v1/engagements/{eid}/tasks", json={"title": "Review", "assignee_id": rev.user_id,
                                                               "sla_days": 1}).json()
    assert mine_rev["due_date"] == (today + timedelta(days=1)).isoformat() and mine_rev["sla_state"] == "due_soon"
    # filters
    assert {t["id"] for t in prep.get("/v1/tasks", params={"mine": True}).json()} == {t1["id"], late["id"]}
    assert [t["id"] for t in admin.get("/v1/tasks", params={"overdue": True}).json()] == [late["id"]]
    assert [t["id"] for t in prep.get("/v1/tasks", params={"mine": True, "overdue": True}).json()] == [late["id"]]
    assert [t["id"] for t in rev.get("/v1/tasks", params={"mine": True, "overdue": True}).json()] == []
    assert admin.get("/v1/tasks", params={"assignee_id": rev.user_id}).json()[0]["id"] == mine_rev["id"]
    # done tasks leave the open list and are never overdue
    r = prep.patch(f"/v1/tasks/{late['id']}", json={"status": "done"})
    assert r.json()["overdue"] is False
    assert admin.get("/v1/tasks", params={"overdue": True}).json() == []
    assert len(admin.get("/v1/tasks", params={"status": "done"}).json()) == 1
    assert len(admin.get("/v1/tasks", params={"status": "all"}).json()) == 3
    assert admin.patch(f"/v1/tasks/{late['id']}", json={"status": "bogus"}).status_code == 422
    # assignee must be staff of this firm
    cl = invite(app := admin.http.app, admin, "client", client_id=e["client"]["id"])
    assert admin.post(f"/v1/engagements/{eid}/tasks", json={"title": "x", "assignee_id": cl.user_id}).status_code == 422
    assert admin.post(f"/v1/engagements/{eid}/tasks", json={"title": "x", "assignee_id": str(uuid.uuid4())}).status_code == 422
    assert cl.get("/v1/tasks").status_code == 403
    # assignment notifies the assignee
    notes = prep.get("/v1/notifications").json()
    assert any(n["kind"] == "assignment" and n["ref_id"] == t1["id"] for n in notes)


def test_F041_overdue_exceptions_surfaced(team):
    admin, prep, rev, e = team
    eid = e["engagement"]["id"]
    with tsession(admin.firm_id) as db:
        run = db.execute(text("insert into recon_runs (id, firm_id, engagement_id, kind, rule_pack, engine_version, input_hash, params, summary, status, created_at) "
                              "values (gen_random_uuid(), :f, :e, 'bank_vs_books', 'rp', '1', 'h', '{}', '{}', 'done', now()) returning id"),
                         {"f": admin.firm_id, "e": eid}).scalar()
        db.execute(text("insert into exceptions (id, firm_id, run_id, engagement_id, stable_key, kind, severity, amount_paise, candidates, status, assignee_id, due_date, created_at) "
                        "values (gen_random_uuid(), :f, :r, :e, 'k1', 'amount_mismatch', 'high', 120000, '[]', 'open', :u, :d, now())"),
                   {"f": admin.firm_id, "r": run, "e": eid, "u": prep.user_id, "d": date.today() - timedelta(days=2)})
    out = prep.get("/v1/tasks/overdue", params={"mine": True}).json()
    assert out["counts"]["exceptions"] == 1 and out["exceptions"][0]["days_overdue"] == 2
    assert rev.get("/v1/tasks/overdue", params={"mine": True}).json()["counts"]["exceptions"] == 0
    # an exception can be the ref of a task
    exc_id = out["exceptions"][0]["id"]
    t = admin.post(f"/v1/engagements/{eid}/tasks", json={"title": "Clear it", "ref_type": "exception", "ref_id": exc_id}).json()
    assert t["due_date"] == (date.today() + timedelta(days=3)).isoformat()  # exception SLA = 3 days


# ---------------------------------------------------------------- F-042 comments / mentions

def _doc(admin, eid, pages=2):
    import pymupdf
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"Page {i + 1}")
    up = admin.post(f"/v1/engagements/{eid}/documents", files=[("files", ("stmt.pdf", doc.tobytes(), "application/pdf"))]).json()
    d = up["results"][0]["document"]
    with tsession(admin.firm_id) as db:
        db.execute(text("update documents set page_count = :p where id = :d"), {"p": pages, "d": d["id"]})
    return admin.get(f"/v1/documents/{d['id']}").json()


def test_F042_comment_tied_to_document_page_and_version(team):
    admin, prep, rev, e = team
    eid = e["engagement"]["id"]
    d = _doc(admin, eid)
    r = rev.post("/v1/comments", json={"ref_type": "document", "ref_id": d["id"], "page_no": 2, "body": "Check closing balance"})
    assert r.status_code == 201, r.text
    c1 = r.json()
    assert c1["document_id"] == d["id"] and c1["page_no"] == 2 and c1["ref_version"] == f"sha256:{d['sha256'][:16]}"
    assert rev.post("/v1/comments", json={"ref_type": "document", "ref_id": d["id"], "page_no": 9, "body": "x"}).status_code == 422
    # a field comment inherits its document + page and pins the field version
    fid = str(uuid.uuid4())
    with tsession(admin.firm_id) as db:
        db.execute(text("insert into extracted_fields (id, firm_id, document_id, field_key, data_type, value_paise, confidence, critical, page_no, bbox, snippet, extractor, parser_version, status) "
                        "values (:i, :f, :d, 'closing_balance', 'money', 1234500, 0.9, true, 2, '[10,20,30,40]', 'Closing 12,345.00', 't', 'p1', 'auto')"),
                   {"i": fid, "f": admin.firm_id, "d": d["id"]})
    cf = rev.post("/v1/comments", json={"ref_type": "field", "ref_id": fid, "body": "Looks off"}).json()
    assert cf["document_id"] == d["id"] and cf["page_no"] == 2 and cf["ref_version"].startswith("p1:")
    assert rev.get("/v1/comments", params={"ref_type": "field", "ref_id": fid}).json()[0]["stale"] is False
    with tsession(admin.firm_id) as db:  # field corrected after the comment
        db.execute(text("update extracted_fields set value_paise = 1234600, status='corrected' where id = :i"), {"i": fid})
    listed = rev.get("/v1/comments", params={"ref_type": "field", "ref_id": fid}).json()
    assert listed[0]["stale"] is True and listed[0]["ref_version"] != listed[0]["current_version"]
    on_page = rev.get("/v1/comments", params={"document_id": d["id"], "page_no": 2}).json()
    assert {c["id"] for c in on_page} == {c1["id"], cf["id"]}
    # mismatched document / other engagement refs are refused
    e2 = new_engagement(admin, client_name="Other")
    d2 = _doc(admin, e2["engagement"]["id"])
    assert rev.post("/v1/comments", json={"ref_type": "field", "ref_id": fid, "document_id": d2["id"], "body": "x"}).status_code == 422
    other = new_firm(admin.http.app, "Other firm")
    assert other.post("/v1/comments", json={"ref_type": "document", "ref_id": d["id"], "body": "x"}).status_code == 404
    assert other.get("/v1/comments", params={"ref_type": "document", "ref_id": d["id"]}).status_code == 404


def test_F042_mentions_create_tasks_and_notifications(team):
    from taxai.messaging.adapters import SANDBOX_OUTBOX
    admin, prep, rev, e = team
    eid = e["engagement"]["id"]
    d = _doc(admin, eid)
    assert prep.post("/v1/devices", json={"expo_push_token": TOKEN, "platform": "android"}).status_code == 201
    before = len(SANDBOX_OUTBOX)
    r = rev.post("/v1/comments", json={"ref_type": "document", "ref_id": d["id"], "page_no": 1,
                                       "body": "@prep please fetch the March page", "mentions": [prep.email]})
    assert r.status_code == 201 and r.json()["mentions"] == [prep.user_id]
    tasks = prep.get("/v1/tasks", params={"mine": True}).json()
    assert len(tasks) == 1 and tasks[0]["ref_type"] == "comment" and tasks[0]["ref_id"] == r.json()["id"]
    notes = prep.get("/v1/notifications", params={"unread": True}).json()
    assert notes[0]["kind"] == "mention" and notes[0]["ref_id"] == r.json()["id"]
    assert prep.post(f"/v1/notifications/{notes[0]['id']}/read").status_code == 200
    assert prep.get("/v1/notifications", params={"unread": True}).json() == []
    # push went to the mentioned user's device, recorded as approved by the human who mentioned
    pushes = SANDBOX_OUTBOX[before:]
    assert pushes and pushes[-1]["recipient"] == TOKEN and pushes[-1]["channel"] == "push"
    ob = admin.get("/v1/outbox", params={"status": "sent"}).json()
    assert ob[0]["channel"] == "push" and ob[0]["approved_by"] == rev.user_id and ob[0]["drafted_by_ai"] is False
    assert rev.post("/v1/comments", json={"ref_type": "document", "ref_id": d["id"], "body": "x",
                                          "mentions": ["nobody@example.com"]}).status_code == 422


# ---------------------------------------------------------------- F-043 outbox

def test_F043_nothing_sends_without_human_approval(team):
    from taxai.messaging.adapters import SANDBOX_OUTBOX
    from taxai.messaging.service import NotApproved, deliver, draft
    admin, prep, rev, e = team
    eid = e["engagement"]["id"]
    m = prep.post("/v1/outbox", json={"channel": "email", "recipient": "client@example.com", "subject": "Docs",
                                      "body": "Please send Form 16", "engagement_id": eid}).json()
    assert m["status"] == "draft" and m["draft"] is True
    n = len(SANDBOX_OUTBOX)
    assert prep.post(f"/v1/outbox/{m['id']}/send").status_code == 409  # not approved
    assert prep.post(f"/v1/outbox/{m['id']}/approve").status_code == 403  # preparers cannot approve
    assert len(SANDBOX_OUTBOX) == n
    assert prep.patch(f"/v1/outbox/{m['id']}", json={"body": "Please send Form 16 and AIS"}).status_code == 200
    assert rev.post(f"/v1/outbox/{m['id']}/approve").json()["status"] == "approved"
    assert prep.patch(f"/v1/outbox/{m['id']}", json={"body": "changed after approval"}).status_code == 409
    sent = prep.post(f"/v1/outbox/{m['id']}/send").json()
    assert sent["status"] == "sent" and sent["sent_at"]
    assert SANDBOX_OUTBOX[-1]["body"] == "Please send Form 16 and AIS" and SANDBOX_OUTBOX[-1]["recipient"] == "client@example.com"
    assert prep.post(f"/v1/outbox/{m['id']}/send").status_code == 409  # no double send
    # AI drafts created by other modules stay drafts; the service itself refuses to deliver them
    with tsession(admin.firm_id) as db:
        ai = draft(db, uuid.UUID(admin.firm_id), None, channel="whatsapp", recipient="+919876543210",
                   body="Reminder: AIS pending", engagement_id=uuid.UUID(eid), drafted_by_ai=True)
        with pytest.raises(NotApproved):
            deliver(db, ai, None)
        ai_id = str(ai.id)
    assert admin.get("/v1/outbox", params={"status": "draft"}).json()[0]["drafted_by_ai"] is True
    rev.post(f"/v1/outbox/{ai_id}/approve")
    assert prep.post(f"/v1/outbox/{ai_id}/send").json()["status"] == "sent"
    assert SANDBOX_OUTBOX[-1]["channel"] == "whatsapp"
    actions = [x["action"] for x in admin.get("/v1/audit", params={"entity_id": m["id"]}).json()]
    assert {"outbox.drafted", "outbox.approved", "outbox.sent"} <= set(actions)
    # validation
    assert prep.post("/v1/outbox", json={"channel": "sms", "recipient": "12345", "body": "x"}).status_code == 422
    assert prep.post("/v1/outbox", json={"channel": "fax", "recipient": "a@b.co", "body": "x"}).status_code == 422


def test_F043_live_adapter_failures_are_recorded_not_lost(team, monkeypatch):
    admin, prep, rev, e = team
    monkeypatch.setenv("TAXAI_MESSAGING_MODE", "live")  # no SMS DLT credentials configured
    m = prep.post("/v1/outbox", json={"channel": "sms", "recipient": "+919876543210", "body": "Docs pending"}).json()
    rev.post(f"/v1/outbox/{m['id']}/approve")
    out = prep.post(f"/v1/outbox/{m['id']}/send").json()
    assert out["status"] == "failed" and "DLT" in out["last_error"]


def test_devices_registration(team):
    admin, prep, rev, e = team
    assert prep.post("/v1/devices", json={"expo_push_token": "not-a-token", "platform": "ios"}).status_code == 422
    assert prep.post("/v1/devices", json={"expo_push_token": TOKEN, "platform": "blackberry"}).status_code == 422
    d1 = prep.post("/v1/devices", json={"expo_push_token": TOKEN, "platform": "ios"}).json()
    d2 = prep.post("/v1/devices", json={"expo_push_token": TOKEN, "platform": "ios"}).json()
    assert d1["id"] == d2["id"] and len(prep.get("/v1/devices").json()) == 1
    assert rev.get("/v1/devices").json() == []
    assert rev.delete(f"/v1/devices/{d1['id']}").status_code == 404
    assert prep.delete(f"/v1/devices/{d1['id']}").status_code == 200


# ---------------------------------------------------------------- live adapters, exercised offline

def _settings(**kw):
    from taxai.messaging.config import MessagingSettings
    return MessagingSettings(messaging_mode="live", **kw)


def test_expo_push_adapter_http_contract():
    from taxai.messaging.adapters import Envelope, ExpoPushAdapter, SendError
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"], seen["auth"] = str(req.url), json.loads(req.content), req.headers.get("authorization")
        return httpx.Response(200, json={"data": [{"status": "ok", "id": "ticket-1"}]})
    a = ExpoPushAdapter(_settings(expo_access_token="tok"), transport=httpx.MockTransport(handler))
    assert a.send(Envelope("push", TOKEN, "You were mentioned", "Mention")) == "ticket-1"
    assert seen["url"] == "https://exp.host/--/api/v2/push/send" and seen["auth"] == "Bearer tok"
    assert seen["body"][0]["to"] == TOKEN and seen["body"][0]["title"] == "Mention"
    bad = ExpoPushAdapter(_settings(), transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"data": [{"status": "error", "message": "DeviceNotRegistered"}]})))
    with pytest.raises(SendError, match="DeviceNotRegistered"):
        bad.send(Envelope("push", TOKEN, "x"))


def test_whatsapp_and_sms_adapters_http_contract():
    from taxai.messaging.adapters import Envelope, SendError, SmsAdapter, WhatsAppAdapter
    seen = []

    def handler(req):
        seen.append((str(req.url), json.loads(req.content), req.headers.get("authorization")))
        if "graph.facebook.com" in str(req.url):
            return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})
        return httpx.Response(200, json={"id": "sms-1"})
    t = httpx.MockTransport(handler)
    with pytest.raises(SendError, match="Meta"):
        WhatsAppAdapter(_settings(), transport=t).send(Envelope("whatsapp", "+919876543210", "hi"))
    wa = WhatsAppAdapter(_settings(whatsapp_token="w", whatsapp_phone_number_id="123", whatsapp_template="doc_reminder"), transport=t)
    assert wa.send(Envelope("whatsapp", "+919876543210", "Please upload AIS")) == "wamid.1"
    url, body, auth = seen[-1]
    assert url.endswith("/123/messages") and body["type"] == "template" and body["template"]["name"] == "doc_reminder"
    assert body["to"] == "919876543210" and auth == "Bearer w"
    sms = SmsAdapter(_settings(sms_api_url="https://sms.example.test/send", sms_api_key="k", sms_sender_id="TAXAIW",
                               sms_dlt_entity_id="1101", sms_dlt_template_id="1107"), transport=t)
    assert sms.send(Envelope("sms", "+919876543210", "Docs pending")) == "sms-1"
    assert seen[-1][1]["dlt_entity_id"] == "1101" and seen[-1][1]["dlt_template_id"] == "1107"


def test_smtp_adapter_live_mode():
    from taxai.messaging.adapters import EmailAdapter, Envelope
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            calls.append(("starttls",))

        def login(self, u, p):
            calls.append(("login", u))

        def send_message(self, m):
            calls.append(("send", m["To"], m["Subject"], m.get_content().strip()))
    a = EmailAdapter(_settings(smtp_host="smtp.example.test", smtp_user="u", smtp_password="p"), smtp_factory=FakeSMTP)
    assert a.send(Envelope("email", "c@example.com", "Body text", "Subject")).endswith("@taxai>")
    assert calls == [("connect", "smtp.example.test", 587), ("starttls",), ("login", "u"),
                     ("send", "c@example.com", "Subject", "Body text")]
