"""Exceptions workflow, transactions API and role checks: F-024, F-022, F-041 (assign/due), T-001 style isolation."""
import uuid
from datetime import date, timedelta

import pytest

from helpers import invite, new_engagement, new_firm
from taxai.db import tenant_session
from taxai.recon import samples


def seed(actor, eng_id, source_kind, rows, **kw):
    with tenant_session(uuid.UUID(actor.firm_id)) as db:
        _, txns = samples.seed_transactions(db, uuid.UUID(actor.firm_id), uuid.UUID(eng_id), source_kind, rows, **kw)
        return [str(t.id) for t in txns]


@pytest.fixture
def world(app):
    admin = new_firm(app)
    e = new_engagement(admin)
    eid = e["engagement"]["id"]
    bank = seed(admin, eid, "bank", samples.bank_rows(), doc_type="bank_statement")
    ledger = seed(admin, eid, "ledger", samples.ledger_rows())
    r = admin.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": "bank_vs_books"})
    assert r.status_code == 201, r.text
    return {"admin": admin, "eid": eid, "client_id": e["client"]["id"], "bank": bank, "ledger": ledger,
            "run": r.json(), "app": app}


def _exc(w, kind):
    return next(x for x in w["admin"].get(f"/v1/engagements/{w['eid']}/exceptions").json() if x["kind"] == kind)


def _audit(actor, eid, action):
    return [x for x in actor.get("/v1/audit", params={"entity_type": "exception", "entity_id": eid}).json()
            if x["action"] == action]


def test_F024_resolve_requires_recorded_disposition_and_reason(world):
    a = world["admin"]
    e = _exc(world, "missing_in_books")
    url = f"/v1/exceptions/{e['id']}/resolve"
    assert a.post(url, json={"disposition": "books_adjusted"}).status_code == 422  # no reason
    assert a.post(url, json={"disposition": "books_adjusted", "reason": "  "}).status_code == 422
    assert a.post(url, json={"disposition": "", "reason": "fixed in books"}).status_code == 422
    assert a.post(url, json={"disposition": "made_up", "reason": "fixed in books"}).status_code == 422
    assert a.post(url, json={"reason": "fixed in books"}).status_code == 422
    assert _exc(world, "missing_in_books")["status"] == "open"

    from taxai import hooks
    fired = []
    hooks.fire("noop")
    hooks._listeners["exception_resolved"].append(lambda db, exc: fired.append((str(exc.id), exc.status)))
    try:
        r = a.post(url, json={"disposition": "books_adjusted", "reason": "Bank charges JV-118 posted 30-04-2025"})
    finally:
        hooks._listeners["exception_resolved"].pop()
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "resolved" and out["disposition"] == "books_adjusted"
    assert out["reason"].startswith("Bank charges") and out["resolved_by"] == a.user_id and out["resolved_at"]
    assert fired == [(e["id"], "resolved")]
    ev = _audit(a, e["id"], "exception.resolved")
    assert ev and ev[0]["before"]["status"] == "open" and ev[0]["after"]["disposition"] == "books_adjusted"
    # already resolved -> must reopen first
    assert a.post(url, json={"disposition": "other", "reason": "again"}).status_code == 409
    # every resolved exception carries a disposition
    assert all(x["disposition"] for x in a.get(f"/v1/engagements/{world['eid']}/exceptions",
                                                params={"status": "resolved"}).json())


def test_F024_manual_match_from_ambiguous_candidates_and_reopen(world):
    a = world["admin"]
    amb = _exc(world, "ambiguous_match")
    cand = amb["candidates"][0]["txn_id"]
    url = f"/v1/exceptions/{amb['id']}/resolve"
    assert a.post(url, json={"disposition": "manual_match", "reason": "per UTR on deposit slip"}).status_code == 422
    # counterpart must be from the other side of the leg (a bank row cannot be matched to a bank row)
    bad = a.post(url, json={"disposition": "manual_match", "reason": "per UTR", "match_txn_id": world["bank"][0]})
    assert bad.status_code == 422
    r = a.post(url, json={"disposition": "manual_match", "reason": "UTR N18044321 matches receipt of 19-04",
                          "match_txn_id": cand})
    assert r.status_code == 200, r.text
    run_id = r.json()["run_id"]
    manual = [m for m in a.get(f"/v1/reconciliations/{run_id}/matches").json() if m["match_type"] == "manual"]
    assert len(manual) == 1 and manual[0]["right_txn_id"] == cand and manual[0]["left_txn_id"] == amb["left_txn_id"]
    # rerun: the manual match follows the (still resolved) exception into the new run
    rr = a.post(f"/v1/engagements/{world['eid']}/reconciliations", json={"kind": "bank_vs_books"}).json()
    assert rr["summary"]["matched_manual"] == 1
    assert [m["match_type"] for m in a.get(f"/v1/reconciliations/{rr['id']}/matches").json()].count("manual") == 1
    # reopen (reviewer) clears the disposition and removes the manual match; audit keeps the history
    r = a.post(f"/v1/exceptions/{amb['id']}/reopen", json={"reason": "wrong receipt picked"})
    assert r.status_code == 200 and r.json()["status"] == "open" and r.json()["disposition"] is None
    assert not [m for m in a.get(f"/v1/reconciliations/{rr['id']}/matches").json() if m["match_type"] == "manual"]
    ev = _audit(a, amb["id"], "exception.reopened")
    assert ev[0]["before"]["disposition"] == "manual_match" and ev[0]["after"]["reopen_reason"] == "wrong receipt picked"


def test_waive_needs_reason_and_reviewer(world):
    a, app = world["admin"], world["app"]
    preparer = invite(app, a, "preparer")
    reviewer = invite(app, a, "reviewer")
    e = _exc(world, "missing_in_bank")
    url = f"/v1/exceptions/{e['id']}/waive"
    assert preparer.post(url, json={"reason": "immaterial"}).status_code == 403
    assert reviewer.post(url, json={"reason": ""}).status_code == 422
    r = reviewer.post(url, json={"reason": "Cash voucher wrongly posted to bank; immaterial ₹2,150"})
    assert r.status_code == 200 and r.json()["status"] == "waived" and r.json()["disposition"] == "waived"
    assert preparer.post(f"/v1/exceptions/{e['id']}/reopen").status_code == 403
    assert reviewer.post(f"/v1/exceptions/{e['id']}/reopen").status_code == 200
    # a preparer can resolve
    r = preparer.post(f"/v1/exceptions/{e['id']}/resolve",
                      json={"disposition": "books_adjusted", "reason": "Reclassified to cash book"})
    assert r.status_code == 200


def test_client_role_cannot_resolve_or_view(world):
    a, app = world["admin"], world["app"]
    client = invite(app, a, "client", client_id=world["client_id"])
    e = _exc(world, "missing_in_books")
    assert client.post(f"/v1/exceptions/{e['id']}/resolve",
                       json={"disposition": "other", "reason": "looks fine to me"}).status_code == 403
    assert client.post(f"/v1/exceptions/{e['id']}/waive", json={"reason": "ok"}).status_code == 403
    assert client.patch(f"/v1/exceptions/{e['id']}", json={"due_date": "2026-01-01"}).status_code == 403
    assert client.get(f"/v1/engagements/{world['eid']}/exceptions").status_code == 403
    assert client.get(f"/v1/engagements/{world['eid']}/transactions").status_code == 403
    assert client.post(f"/v1/engagements/{world['eid']}/reconciliations", json={"kind": "bank_vs_books"}).status_code == 403
    assert _exc(world, "missing_in_books")["status"] == "open"


def test_other_firm_cannot_see_or_resolve(world):
    other = new_firm(world["app"], "Other Firm")
    e = _exc(world, "missing_in_books")
    assert other.get(f"/v1/exceptions/{e['id']}").status_code == 404
    assert other.post(f"/v1/exceptions/{e['id']}/resolve", json={"disposition": "other", "reason": "x" * 5}).status_code == 404
    assert other.get(f"/v1/reconciliations/{world['run']['id']}").status_code == 404
    assert other.get(f"/v1/engagements/{world['eid']}/transactions").status_code == 404
    assert other.patch(f"/v1/transactions/{world['bank'][0]}", json={"account_code": "X", "reason": "test"}).status_code == 404


def test_F041_assign_and_due_date_with_overdue_filter(world):
    a, app = world["admin"], world["app"]
    preparer = invite(app, a, "preparer")
    client = invite(app, a, "client", client_id=world["client_id"])
    e = _exc(world, "amount_mismatch")
    url = f"/v1/exceptions/{e['id']}"
    assert a.patch(url, json={"assignee_id": client.user_id}).status_code == 422  # clients are not assignees
    assert a.patch(url, json={"assignee_id": str(uuid.uuid4())}).status_code == 422
    past = (date.today() - timedelta(days=2)).isoformat()
    r = a.patch(url, json={"assignee_id": preparer.user_id, "due_date": past})
    assert r.status_code == 200 and r.json()["assignee_id"] == preparer.user_id and r.json()["overdue"] is True
    lst = a.get(f"/v1/engagements/{world['eid']}/exceptions", params={"overdue": True}).json()
    assert [x["id"] for x in lst] == [e["id"]]
    mine = a.get(f"/v1/engagements/{world['eid']}/exceptions", params={"assignee_id": preparer.user_id}).json()
    assert [x["id"] for x in mine] == [e["id"]]
    assert _audit(a, e["id"], "exception.assigned")[0]["after"]["assignee_id"] == preparer.user_id
    # clearing the due date explicitly
    assert a.patch(url, json={"due_date": None}).json()["due_date"] is None
    assert a.patch(url, json={"severity": "low"}).status_code == 422  # unknown field
    # assignment and due date survive a rerun
    a.patch(url, json={"due_date": past})
    a.post(f"/v1/engagements/{world['eid']}/reconciliations", json={"kind": "bank_vs_books"})
    again = a.get(url).json()
    assert again["assignee_id"] == preparer.user_id and again["due_date"] == past


def test_exception_filters_and_ordering(world):
    a = world["admin"]
    eid = world["eid"]
    allx = a.get(f"/v1/engagements/{eid}/exceptions").json()
    assert len(allx) == 5
    assert {x["kind"] for x in a.get(f"/v1/engagements/{eid}/exceptions", params={"kind": "bank_vs_books"}).json()} \
        == {x["kind"] for x in allx}
    assert len(a.get(f"/v1/engagements/{eid}/exceptions", params={"kind": "ambiguous_match"}).json()) == 2
    assert a.get(f"/v1/engagements/{eid}/exceptions", params={"status": "resolved"}).json() == []
    sev = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    assert [sev[x["severity"]] for x in allx] == sorted(sev[x["severity"]] for x in allx)
    one = a.get(f"/v1/exceptions/{allx[0]['id']}").json()
    assert one["stable_key"] == allx[0]["stable_key"] and one["explanation"]
    assert a.get(f"/v1/exceptions/{uuid.uuid4()}").status_code == 404


def test_transactions_list_and_patch_money_not_editable(world):
    a = world["admin"]
    eid = world["eid"]
    allt = a.get(f"/v1/engagements/{eid}/transactions").json()
    assert len(allt) == 14
    bank = a.get(f"/v1/engagements/{eid}/transactions", params={"source_kind": "bank"}).json()
    assert len(bank) == 7 and all(t["source_kind"] == "bank" for t in bank)
    t = bank[0]
    assert t["document_id"] and t["page_no"] == 1 and len(t["bbox"]) == 4 and t["parser_version"]
    assert t["snippet"] and t["evidence"]["document_id"] == t["document_id"]
    url = f"/v1/transactions/{t['id']}"
    assert a.patch(url, json={"amount_paise": 1, "reason": "typo"}).status_code == 422
    assert a.patch(url, json={"txn_date": "2025-01-01", "reason": "typo"}).status_code == 422
    assert a.patch(url, json={"account_code": "SALES"}).status_code == 422  # reason required
    assert a.patch(url, json={"reason": "nothing"}).status_code == 422
    r = a.patch(url, json={"account_code": "DEBTORS-SHARMA", "description": "Receipt from Sharma Traders",
                           "reason": "Coding per debtor ledger"})
    assert r.status_code == 200
    assert r.json()["account_code"] == "DEBTORS-SHARMA" and r.json()["amount_paise"] == t["amount_paise"]
    ev = [x for x in a.get("/v1/audit", params={"entity_type": "transaction", "entity_id": t["id"]}).json()]
    assert ev[0]["action"] == "transaction.updated" and ev[0]["before"]["account_code"] is None
    assert ev[0]["after"]["account_code"] == "DEBTORS-SHARMA" and ev[0]["meta"]["reason"] == "Coding per debtor ledger"
    reviewer = invite(world["app"], a, "reviewer")
    assert reviewer.patch(url, json={"account_code": "X", "reason": "recode"}).status_code == 200
    # superseded rows are hidden unless asked for
    from taxai.models import Transaction
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        db.get(Transaction, uuid.UUID(t["id"])).superseded = True
    assert len(a.get(f"/v1/engagements/{eid}/transactions").json()) == 13
    assert len(a.get(f"/v1/engagements/{eid}/transactions", params={"include_superseded": True}).json()) == 14


def test_dispositions_listed(world):
    codes = {d["code"] for d in world["admin"].get("/v1/exception-dispositions").json()}
    assert {"manual_match", "timing_difference", "books_adjusted", "accepted_difference"} <= codes
