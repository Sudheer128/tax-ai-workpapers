"""AI-06 checklist advice + F-043 client communications assistant (drafts only, never sent)."""
from sqlalchemy import select

from helpers import invite, new_engagement, new_firm
from test_ai_fixtures import U, seed_checklist
from taxai.ai import gateway
from taxai.ai.gateway import AIResult
from taxai.db import tenant_session
from taxai.models import OutboxMessage


def _setup(app, with_client_user=True):
    a = new_firm(app)
    e = new_engagement(a)
    eid = e["engagement"]["id"]
    ids = {
        "form16": seed_checklist(a, eid, "form16", "Form 16"),
        "ais": seed_checklist(a, eid, "ais", "Annual Information Statement"),
        "cg": seed_checklist(a, eid, "capital_gains", "Capital gains statement", status="waived",
                             waived_reason="no securities sold"),
        "bank": seed_checklist(a, eid, "bank_statement", "Bank statements", status="received"),
    }
    cl = invite(app, a, "client", client_id=e["client"]["id"]) if with_client_user else None
    return a, eid, ids, cl


def _outbox(actor):
    with tenant_session(U(actor.firm_id)) as db:
        rows = db.scalars(select(OutboxMessage)).all()
        for r in rows:
            db.expunge(r)
        return rows


def test_AI06_checklist_advice_lists_missing_and_respects_waived(app):
    a, eid, ids, _ = _setup(app)
    adv = a.get(f"/v1/engagements/{eid}/checklist-advice").json()
    assert {m["id"] for m in adv["missing"]} == {ids["form16"], ids["ais"]}
    assert [w["id"] for w in adv["waived"]] == [ids["cg"]] and adv["waived"][0]["reason"] == "no securities sold"
    assert adv["received_count"] == 1 and adv["draft"] is True
    f16 = next(m for m in adv["missing"] if m["id"] == ids["form16"])
    assert "employer" in f16["advice"] and "2025-26" in f16["advice"]
    assert "Capital gains" not in str(adv["missing"])


def test_F043_outreach_creates_specific_ai_draft_never_sent(app):
    a, eid, ids, cl = _setup(app)
    r = a.post(f"/v1/engagements/{eid}/outreach-draft", json={})
    assert r.status_code == 201, r.text
    out = r.json()
    msg = out["outbox_message"]
    assert msg["status"] == "draft" and msg["drafted_by_ai"] is True and msg["recipient"] == cl.email
    assert "Form 16" in msg["body"] and "Annual Information Statement" in msg["body"]
    assert "Capital gains" not in msg["body"] and "Bank statements" not in msg["body"]
    rows = _outbox(a)
    assert len(rows) == 1 and rows[0].status == "draft" and rows[0].sent_at is None and rows[0].approved_by is None
    assert rows[0].drafted_by_ai is True


def test_F043_waived_items_are_skipped_even_if_requested(app):
    a, eid, ids, _ = _setup(app)
    r = a.post(f"/v1/engagements/{eid}/outreach-draft", json={"item_ids": [ids["cg"], ids["form16"]]})
    out = r.json()
    assert r.status_code == 201 and out["skipped_waived"] == [ids["cg"]]
    assert [i["id"] for i in out["items"]] == [ids["form16"]]
    assert "Capital gains" not in out["outbox_message"]["body"]
    r = a.post(f"/v1/engagements/{eid}/outreach-draft", json={"item_ids": [ids["cg"]]})
    assert r.status_code == 409


def test_F043_model_draft_that_breaks_rules_is_replaced(app, monkeypatch):
    a, eid, ids, _ = _setup(app)
    bad = {"subject": "Docs", "body": "Please send Form 16, Annual Information Statement and your Capital gains "
                                      "statement by 31 July. Tax due is 45,000."}
    monkeypatch.setitem(gateway._offline, "outreach", lambda **kw: AIResult(data=bad))
    out = a.post(f"/v1/engagements/{eid}/outreach-draft", json={}).json()
    assert out["source"] == "rule" and "Capital gains" not in out["outbox_message"]["body"]
    assert "45,000" not in out["outbox_message"]["body"] and out["outbox_message"]["status"] == "draft"


def test_F043_recipient_required_and_permissions(app):
    a, eid, ids, _ = _setup(app, with_client_user=False)
    assert a.post(f"/v1/engagements/{eid}/outreach-draft", json={}).status_code == 422
    r = a.post(f"/v1/engagements/{eid}/outreach-draft", json={"recipient": "client@example.com", "channel": "email"})
    assert r.status_code == 201 and r.json()["outbox_message"]["recipient"] == "client@example.com"
    assert a.post(f"/v1/engagements/{eid}/outreach-draft", json={"channel": "fax", "recipient": "x"}).status_code == 422
    assert new_firm(app, "Other").post(f"/v1/engagements/{eid}/outreach-draft", json={}).status_code == 404
