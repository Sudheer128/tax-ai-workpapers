"""F-031 / AI-05 Ask your documents: cited answers or explicit abstention (T-005), engagement-scoped retrieval."""
import re
import uuid

from helpers import invite, new_engagement, new_firm
from test_ai_fixtures import seed_document, seed_field
from taxai.ai import gateway
from taxai.ai.gateway import AIResult
from taxai.db import tenant_session
from taxai.models import Document

FORM16_P1 = "FORM 16 PART A\nCertificate under section 203\nEmployer TAN: MUMA12345B\nAssessment year 2026-27"
FORM16_P2 = ("FORM 16 PART B\nGross salary: 18,50,000.00\nStandard deduction: 75,000.00\n"
             "Total tax deducted at source (TDS): 1,25,000.00")
BANK = "HDFC Bank statement April 2025\n01-04-2025 Opening balance 2,10,000.00\n05-04-2025 NEFT salary credit 1,40,000.00"


def _eng(app):
    a = new_firm(app)
    e = new_engagement(a)
    eid = e["engagement"]["id"]
    doc = seed_document(a, eid, "form16.pdf", [FORM16_P1, FORM16_P2], doc_type="form16")
    seed_document(a, eid, "bank.pdf", [BANK], doc_type="bank_statement")
    return a, e, eid, doc


def test_F031_answer_cites_exact_source_page_and_field(app):
    a, _, eid, doc = _eng(app)
    fid = seed_field(a, doc, "tds_total", value_paise=12500000, page_no=2,
                     snippet="Total tax deducted at source (TDS): 1,25,000.00")
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much TDS was deducted at source?"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["abstained"] is False and body["draft"] is True
    assert "1,25,000.00" in body["answer"]
    c = body["citations"][0]
    assert c["document_id"] == doc and c["page_no"] == 2 and "1,25,000.00" in c["snippet"] and c["field_id"] == fid
    ev = [x for x in a.get("/v1/audit").json() if x["action"] == "ai.ask"][0]
    assert "TDS" not in str(ev)  # audit keeps metadata, not the question text


def test_T005_absent_tax_amount_gives_clear_not_found_and_no_number(app):
    a, _, eid, _ = _eng(app)
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much advance tax was paid in March?"})
    body = r.json()
    assert r.status_code == 200 and body["abstained"] is True and body["citations"] == []
    assert "not found" in body["answer"].lower()
    assert not re.search(r"\d", body["answer"])


def test_T005_invented_number_is_removed_even_if_model_hallucinates(app, monkeypatch):
    a, _, eid, _ = _eng(app)

    def hallucinate(system, messages, schema, documents):
        claim = "Advance tax of 45,000.00 was paid."
        return AIResult(text=claim, citations=[{"document_index": 0, "cited_text": "Gross salary", "claim": claim}])
    monkeypatch.setitem(gateway._offline, "ask", hallucinate)
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "What tax was paid on the gross salary?"})
    body = r.json()
    assert body["abstained"] is True and "45,000" not in body["answer"] and body["removed_unsupported"] == 1


def test_F031_unsupported_sentence_removed_supported_kept(app, monkeypatch):
    a, _, eid, _ = _eng(app)

    def partly(system, messages, schema, documents):
        idx = next(i for i, d in enumerate(documents) if "Gross salary" in d["source"]["data"])
        txt = "Gross salary is 18,50,000.00 per Form 16. Net taxable income is 17,75,000.00."
        return AIResult(text=txt, citations=[{"document_index": idx, "cited_text": "Gross salary: 18,50,000.00",
                                              "claim": txt}])
    monkeypatch.setitem(gateway._offline, "ask", partly)
    body = a.post(f"/v1/engagements/{eid}/ask", json={"question": "What is the gross salary?"}).json()
    assert body["abstained"] is False and "18,50,000.00" in body["answer"]
    assert "17,75,000.00" not in body["answer"] and body["removed_unsupported"] == 1


def test_F031_answer_without_citations_abstains(app, monkeypatch):
    a, _, eid, _ = _eng(app)
    monkeypatch.setitem(gateway._offline, "ask", lambda **kw: AIResult(text="Gross salary is high."))
    body = a.post(f"/v1/engagements/{eid}/ask", json={"question": "What is the gross salary?"}).json()
    assert body["abstained"] is True


def test_F031_nothing_relevant_abstains_without_calling_model(app, monkeypatch):
    a, _, eid, _ = _eng(app)
    calls = []
    monkeypatch.setitem(gateway._offline, "ask", lambda **kw: calls.append(1) or AIResult(text="x"))
    body = a.post(f"/v1/engagements/{eid}/ask", json={"question": "What gratuity was received on retirement?"}).json()
    assert body["abstained"] is True and body["model_called"] is False and calls == []


def test_AI05_cross_client_retrieval_denied(app):
    a = new_firm(app)
    e1 = new_engagement(a, client_name="Client One")["engagement"]["id"]
    e2 = new_engagement(a, client_name="Client Two")["engagement"]["id"]
    seed_document(a, e2, "lic.pdf", ["LIC premium receipt\nPremium paid under section 80C: 50,000.00"])
    body = a.post(f"/v1/engagements/{e1}/ask", json={"question": "How much LIC premium was paid?"}).json()
    assert body["abstained"] is True and "50,000" not in str(body)
    body = a.post(f"/v1/engagements/{e2}/ask", json={"question": "How much LIC premium was paid?"}).json()
    assert body["abstained"] is False and "50,000.00" in body["answer"]
    # another firm cannot even reach the engagement
    other = new_firm(app, "Other Firm")
    assert other.post(f"/v1/engagements/{e2}/ask", json={"question": "LIC premium?"}).status_code == 404


def test_AI05_rejected_documents_and_client_portal_excluded(app):
    a = new_firm(app)
    e = new_engagement(a)
    eid = e["engagement"]["id"]
    seed_document(a, eid, "bad.pdf", ["LIC premium paid: 50,000.00"], status="rejected")
    body = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much LIC premium was paid?"}).json()
    assert body["abstained"] is True and body["model_called"] is False
    cl = invite(app, a, "client", client_id=e["client"]["id"])
    assert cl.post(f"/v1/engagements/{eid}/ask", json={"question": "LIC premium?"}).status_code == 403


def test_AI05_only_reviewed_documents_are_searched(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    doc = seed_document(a, eid, "lic.pdf", ["LIC premium paid: 50,000.00"], status="needs_review")
    body = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much LIC premium was paid?"}).json()
    assert body["abstained"] is True and body["model_called"] is False and body["unreviewed_documents_skipped"] == 1
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        db.get(Document, uuid.UUID(doc)).status = "ready"  # reviewer finished the document
    body = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much LIC premium was paid?"}).json()
    assert body["abstained"] is False and "50,000.00" in body["answer"] and body["unreviewed_documents_skipped"] == 0
