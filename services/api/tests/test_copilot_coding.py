"""F-035 AI transaction coding suggestions: own-firm few-shot only, confidence + reason, reviewer approve/reject/bulk."""
from helpers import invite, new_engagement, new_firm
from test_ai_fixtures import get_row, seed_document, seed_txn
from taxai.ai import gateway
from taxai.copilot.models import CodingSuggestion
from taxai.models import Transaction

SECRET_CODE = "B-SECRET-LEDGER"


def _setup(app):
    a = new_firm(app, "Coding A")
    eid = new_engagement(a)["engagement"]["id"]
    doc = seed_document(a, eid, "bank.pdf", ["bank"])
    seed_txn(a, eid, doc, amount_paise=450000, description="MSEB electricity bill April", account_code="Power & Fuel")
    seed_txn(a, eid, doc, amount_paise=5000000, description="Office rent April to Sharma Estates", account_code="Rent")
    t = {
        "power": seed_txn(a, eid, doc, amount_paise=470000, description="MSEB electricity bill May", row_index=1),
        "rent": seed_txn(a, eid, doc, amount_paise=5000000, description="Office rent May to Sharma Estates", row_index=2),
        "odd": seed_txn(a, eid, doc, amount_paise=12300, description="ZQX 99 misc", row_index=3),
    }
    b = new_firm(app, "Coding B")
    beid = new_engagement(b)["engagement"]["id"]
    bdoc = seed_document(b, beid, "bank.pdf", ["bank"])
    seed_txn(b, beid, bdoc, amount_paise=470000, description="MSEB electricity bill May", account_code=SECRET_CODE)
    return a, eid, t, b


def test_F035_suggestions_from_own_firm_codes_with_confidence_reason_never_auto_posted(app, monkeypatch):
    a, eid, t, _ = _setup(app)
    seen = []
    original = gateway._offline["coding"]

    def spy(system, messages, schema, documents):
        seen.append(repr(messages))
        return original(system=system, messages=messages, schema=schema, documents=documents)
    monkeypatch.setitem(gateway._offline, "coding", spy)
    r = a.post(f"/v1/engagements/{eid}/coding-suggestions", json={})
    assert r.status_code == 200, r.text
    out = {s["txn_id"]: s for s in r.json()}
    assert out[t["power"]]["suggested_code"] == "Power & Fuel" and out[t["rent"]]["suggested_code"] == "Rent"
    assert t["odd"] not in out  # nothing similar: no guess
    for s in out.values():
        assert 0 < s["confidence"] <= 1 and s["reason"] and s["status"] == "pending" and s["draft"] is True
    assert SECRET_CODE not in r.text and SECRET_CODE not in "".join(seen)  # never cross-tenant
    assert get_row(a, Transaction, t["power"]).account_code is None  # never auto-posts
    assert a.get(f"/v1/engagements/{eid}/coding-suggestions").json()[0]["status"] == "pending"


def test_F035_codes_outside_the_firm_label_set_are_dropped(app, monkeypatch):
    a, eid, t, _ = _setup(app)
    from taxai.ai.gateway import AIResult
    data = {"suggestions": [{"txn": "T1", "account_code": "Invented Code", "confidence": 0.99, "reason": "x"}]}
    monkeypatch.setitem(gateway._offline, "coding", lambda **kw: AIResult(data=data))
    assert a.post(f"/v1/engagements/{eid}/coding-suggestions", json={}).json() == []


def test_F035_reviewer_can_approve_reject_and_bulk_correct(app):
    a, eid, t, b = _setup(app)
    a.post(f"/v1/engagements/{eid}/coding-suggestions", json={})
    prep = invite(app, a, "preparer")
    items = [{"txn_id": t["power"], "accept": True},
             {"txn_id": t["rent"], "accept": False}]
    assert prep.post("/v1/coding-suggestions/apply", json={"items": items}).status_code == 403
    reviewer = invite(app, a, "reviewer")
    r = reviewer.post("/v1/coding-suggestions/apply", json={"items": items})
    assert r.status_code == 200, r.text
    assert r.json()["approved"] == 1 and r.json()["rejected"] == 1
    assert get_row(a, Transaction, t["power"]).account_code == "Power & Fuel"
    assert get_row(a, Transaction, t["rent"]).account_code is None
    # bulk correct: one corrected suggestion-less txn plus a corrected suggested one
    a.post(f"/v1/engagements/{eid}/coding-suggestions", json={"txn_ids": [t["rent"]]})
    r = reviewer.post("/v1/coding-suggestions/apply", json={"items": [
        {"txn_id": t["rent"], "account_code": "Rent - Office", "accept": True},
        {"txn_id": t["odd"], "account_code": "Sundry", "accept": True}]})
    assert r.json()["corrected"] == 2
    assert get_row(a, Transaction, t["rent"]).account_code == "Rent - Office"
    assert get_row(a, Transaction, t["odd"]).account_code == "Sundry"
    statuses = {e["action"] for e in a.get("/v1/audit").json()}
    assert {"coding.approved", "coding.rejected", "coding.corrected"} <= statuses
    # corrected codes become the firm's own label set for the next round
    from test_ai_fixtures import U
    from taxai.db import tenant_session
    from sqlalchemy import select
    with tenant_session(U(a.firm_id)) as db:
        st = {s.status for s in db.scalars(select(CodingSuggestion))}
    assert {"approved", "rejected", "corrected"} <= st
    # other firm cannot touch these transactions
    assert b.post("/v1/coding-suggestions/apply", json={"items": [{"txn_id": t["odd"], "account_code": "X",
                                                                     "accept": True}]}).status_code == 404


def test_F035_no_approved_codings_means_no_suggestions(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    doc = seed_document(a, eid, "bank.pdf", ["bank"])
    seed_txn(a, eid, doc, amount_paise=100, description="anything")
    assert a.post(f"/v1/engagements/{eid}/coding-suggestions", json={}).status_code == 409
