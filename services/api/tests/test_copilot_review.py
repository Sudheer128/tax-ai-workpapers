"""F-032 exception explanations (AI-04), F-033 missing-evidence suggestions, F-034 review memo (AI-08)."""
import json
from datetime import date

from helpers import invite, new_engagement, new_firm
from test_ai_fixtures import (get_row, seed_checklist, seed_document, seed_exception, seed_field, seed_txn,
                              seed_workpaper)
from taxai.ai import gateway
from taxai.ai.gateway import AIResult
from taxai.models import ReconException, Transaction


def _mismatch(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    bank = seed_document(a, eid, "bank.pdf", ["bank"])
    books = seed_document(a, eid, "ledger.pdf", ["ledger"])
    left = seed_txn(a, eid, bank, amount_paise=1000000, description="NEFT ACME TRADERS", txn_date=date(2025, 6, 3))
    right = seed_txn(a, eid, books, amount_paise=1050000, description="Acme Traders invoice 771", source_kind="ledger",
                     txn_date=date(2025, 6, 1))
    x = seed_exception(a, eid, kind="amount_mismatch", amount_paise=50000, left=left, right=right)
    return a, eid, x, left, right


# ---------------------------------------------------------------- F-032 / AI-04

def test_F032_explanation_uses_evidence_and_never_changes_amounts(app):
    a, eid, x, left, right = _mismatch(app)
    r = a.post(f"/v1/exceptions/{x}/explain")
    assert r.status_code == 200, r.text
    ex = r.json()
    assert ex["draft"] is True and ex["status"] == "draft" and ex["numeric_check"] == "passed"
    assert ex["hypotheses"] and all(h["citations"] for h in ex["hypotheses"]) and ex["next_evidence"]
    assert "500.00" in ex["hypotheses"][0]["text"]  # difference computed deterministically, quoted by the model
    assert {c["txn_id"] for c in ex["citations"]} == {left, right}
    assert all(c["document_id"] and c["page_no"] == 1 for c in ex["citations"])
    stored = get_row(a, ReconException, x)
    assert stored.ai_explanation["hypotheses"] == ex["hypotheses"]
    assert stored.amount_paise == 50000 and stored.status == "open"
    assert get_row(a, Transaction, left).amount_paise == 1000000
    assert get_row(a, Transaction, right).amount_paise == 1050000


def test_F032_numeric_consistency_check_rejects_invented_numbers(app, monkeypatch):
    a, eid, x, _, _ = _mismatch(app)

    def wrong(system, messages, schema, documents):
        data = {"summary": "Mismatch.", "hypotheses": [{"hypothesis": "Bank charges of 750.00 were deducted.",
                                                         "evidence": ["E1"], "likelihood": "high"}],
                "next_evidence": ["Bank advice"]}
        return AIResult(text=json.dumps(data), data=data)
    monkeypatch.setitem(gateway._offline, "explain", wrong)
    r = a.post(f"/v1/exceptions/{x}/explain")
    assert r.status_code == 422 and "750.00" in r.text
    assert get_row(a, ReconException, x).ai_explanation is None
    assert any(e["action"] == "exception.ai_explanation_rejected" for e in a.get("/v1/audit").json())


def test_F032_rejected_external_answer_falls_back_to_rule_based(app, monkeypatch):
    a, eid, x, left, right = _mismatch(app)
    from taxai.copilot import explain as explain_mod
    bad = {"summary": "Mismatch on the 16th.", "hypotheses": [{"hypothesis": "Bank charges of 750.00 were deducted.",
                                                               "evidence": ["E1"], "likelihood": "high"}],
           "next_evidence": ["Bank advice"]}
    monkeypatch.setattr(explain_mod.gateway, "complete",
                        lambda *a_, **kw: AIResult(text=json.dumps(bad), data=bad, model="gemini-x", route="gemini"))
    r = a.post(f"/v1/exceptions/{x}/explain")
    assert r.status_code == 200, r.text
    ex = r.json()
    assert ex["route"] == "offline" and ex["numeric_check"] == "passed"
    assert ex["fallback"]["reason"] == "numeric_inconsistency" and ex["fallback"]["rejected_route"] == "gemini"
    assert "750.00" in ex["fallback"]["numbers"] and "750.00" not in json.dumps(ex["hypotheses"])
    assert "500.00" in ex["hypotheses"][0]["text"]
    assert get_row(a, ReconException, x).amount_paise == 50000
    assert any(e["action"] == "exception.ai_explanation_rejected" for e in a.get("/v1/audit").json())


def test_F032_hypotheses_must_cite_evidence(app, monkeypatch):
    a, eid, x, _, _ = _mismatch(app)
    data = {"summary": "s", "hypotheses": [{"hypothesis": "Timing.", "evidence": ["E9"], "likelihood": "low"}],
            "next_evidence": []}
    monkeypatch.setitem(gateway._offline, "explain", lambda **kw: AIResult(data=data))
    assert a.post(f"/v1/exceptions/{x}/explain").status_code == 422


def test_AI04_reviewer_approves_note_and_tenant_isolation(app):
    a, eid, x, _, _ = _mismatch(app)
    prep = invite(app, a, "preparer")
    assert prep.post(f"/v1/exceptions/{x}/explain").status_code == 200
    assert prep.post(f"/v1/exceptions/{x}/explanation/approve").status_code == 403
    r = a.post(f"/v1/exceptions/{x}/explanation/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["ai_generated"] is True
    assert new_firm(app, "Other").post(f"/v1/exceptions/{x}/explain").status_code == 404


# ---------------------------------------------------------------- F-033

def test_F033_every_suggestion_maps_to_an_unresolved_gap(app, monkeypatch):
    a, eid, x_open, left, _ = _mismatch(app)
    x_done = seed_exception(a, eid, kind="missing_in_books", amount_paise=99900, left=left, status="resolved")
    missing = seed_checklist(a, eid, "form16", "Form 16")
    waived = seed_checklist(a, eid, "capital_gains", "Capital gains statement", status="waived",
                            waived_reason="no sales")
    received = seed_checklist(a, eid, "bank_statement", "Bank statements", status="received")
    optional = seed_checklist(a, eid, "rent_receipt", "Rent receipts", required=False)
    original = gateway._offline["evidence_suggest"]

    def plus_bogus(system, messages, schema, documents):
        res = original(system=system, messages=messages, schema=schema, documents=documents)
        res.data["suggestions"].append({"gap": "G99", "suggestion": "Ask for everything", "document_types": []})
        res.data["suggestions"].append({"gap": "G1", "suggestion": "Get the 7,77,777.00 refund letter",
                                        "document_types": []})
        return res
    monkeypatch.setitem(gateway._offline, "evidence_suggest", plus_bogus)
    out = a.get(f"/v1/engagements/{eid}/evidence-suggestions").json()
    gap_ids = {s["gap"]["id"] for s in out}
    assert gap_ids == {x_open, missing}
    assert not gap_ids & {x_done, waived, received, optional}
    assert all(s["suggestion"] and s["draft"] for s in out)
    assert "Ask for everything" not in str(out) and "7,77,777" not in str(out)
    form16 = next(s for s in out if s["gap"]["id"] == missing)
    assert "Form 16" in form16["suggestion"] and form16["gap"]["type"] == "checklist"


def test_F033_no_gaps_no_suggestions(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    seed_checklist(a, eid, "form16", "Form 16", status="received")
    assert a.get(f"/v1/engagements/{eid}/evidence-suggestions").json() == []


# ---------------------------------------------------------------- F-034 / AI-08

def _memo_setup(app):
    a, eid, x_open, left, right = _mismatch(app)
    x_res = seed_exception(a, eid, kind="missing_in_books", amount_paise=250000, left=left, status="resolved",
                           disposition="recorded_in_books", reason="Bank charges posted in June")
    x_wv = seed_exception(a, eid, kind="missing_in_source", amount_paise=12345, right=right, status="waived",
                          reason="Immaterial rounding")
    doc = seed_document(a, eid, "form16.pdf", ["Gross salary: 18,50,000.00"])
    f_ok = seed_field(a, doc, "gross_salary", value_paise=185000000, status="confirmed")
    seed_field(a, doc, "tds_total", value_paise=9999900, status="needs_review")
    wp = seed_workpaper(a, eid)
    return a, eid, {"open": x_open, "resolved": x_res, "waived": x_wv, "field": f_ok, "wp": wp}


def test_F034_memo_uses_only_verified_facts_labelled_unapproved_links_validated(app):
    a, eid, ids = _memo_setup(app)
    r = a.post(f"/v1/engagements/{eid}/review-memo")
    assert r.status_code == 200, r.text
    m = r.json()
    assert m["status"] == "draft" and m["approved"] is False and "UNAPPROVED" in m["label"]
    text = json.dumps(m)
    assert "2,500.00" in text and "18,50,000.00" in text and "123.45" in text
    assert "99,999.00" not in text  # unverified field excluded
    assert ids["open"] not in text  # open exception is not a verified fact
    sources = [s for sec in m["sections"] for st in sec["statements"] for s in st["sources"]]
    assert sources and all(s["validated"] for s in sources)
    assert {s["id"] for s in sources} == {ids["resolved"], ids["waived"], ids["field"], ids["wp"]}
    for s in sources:
        assert s["url"].startswith("/v1/") and s["id"] in s["url"]
    # every numerical statement is cited
    for sec in m["sections"]:
        for st in sec["statements"]:
            assert st["sources"]
    assert a.get(f"/v1/engagements/{eid}/review-memos").json()[0]["id"] == m["id"]


def test_F034_uncited_or_wrongly_cited_numbers_removed(app, monkeypatch):
    a, eid, ids = _memo_setup(app)
    data = {"title": "Memo", "sections": [{"heading": "Findings", "statements": [
        {"text": "Gross salary is 18,50,000.00.", "sources": ["F1"]},
        {"text": "Total income is 17,75,000.00.", "sources": []},
        {"text": "Refund of 4,000.00 is due.", "sources": ["F9"]},
        {"text": "Gross salary is 20,00,000.00.", "sources": ["F1"]},
        {"text": "All reconciliations were reviewed.", "sources": []}]}]}
    monkeypatch.setitem(gateway._offline, "memo", lambda **kw: AIResult(data=data))
    m = a.post(f"/v1/engagements/{eid}/review-memo").json()
    texts = [st["text"] for sec in m["sections"] for st in sec["statements"]]
    assert texts == ["Gross salary is 18,50,000.00.", "All reconciliations were reviewed."]
    assert m["removed_statements"] == 3


def test_F034_nothing_verified_conflict(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    assert a.post(f"/v1/engagements/{eid}/review-memo").status_code == 409
