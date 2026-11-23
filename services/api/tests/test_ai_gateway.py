"""F-052 safe AI processing (T-011) and AI-12 vendor-neutral routing."""
import logging
import uuid

from sqlalchemy import select

from helpers import invite, new_engagement, new_firm
from test_ai_fixtures import U, accept_ai_terms, online, seed_document  # noqa: F401  (online is a fixture)
from taxai.ai import gateway
from taxai.ai.gateway import AIProviderError, AIResult
from taxai.db import tenant_session
from taxai.models import AuditEvent, UsageEvent

PAN, ACCT, EMAIL = "ABCPK1234F", "123456789012345", "ravi.kumar@example.com"
FORM16 = (f"FORM 16 Part B\nName of employee: Ravi Kumar  PAN of employee: {PAN}\n"
          f"Salary credited to account {ACCT}; contact {EMAIL}\n"
          "Total tax deducted at source (TDS): 1,25,000.00\nGross salary: 18,50,000.00")


def _setup(app, consent=True):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    seed_document(a, eid, "form16.pdf", [FORM16], doc_type="form16")
    if consent:
        accept_ai_terms(a)
    return a, eid


def _cited_reply(**kw):
    """Fake Claude: answers from the (redacted) document it received, with a native-style citation."""
    doc = kw["documents"][0]["source"]["data"]
    line = next(ln for ln in doc.splitlines() if "PAN of employee" in ln)
    ph = line.split("PAN of employee: ")[1].split()[0]
    return AIResult(text=f"The employee PAN is {ph}.", model="claude-opus-5-5",
                    citations=[{"document_index": 0, "cited_text": line, "claim": f"The employee PAN is {ph}."}],
                    usage={"input_tokens": 1000, "output_tokens": 100, "cost_micros": 1000 * 4 + 100 * 20})


# ---------------------------------------------------------------- T-011 outbound payload inspection

def test_T011_outbound_payload_is_redacted_and_answer_restored(app, online):
    a, eid = _setup(app)
    online["anthropic"].reply = _cited_reply
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": f"What is the PAN of employee {PAN}?"})
    assert r.status_code == 200, r.text
    assert len(online["anthropic"].calls) == 1
    sent = online["anthropic"].calls[0]
    blob = repr(sent)
    for secret in (PAN, ACCT, EMAIL):
        assert secret not in blob, f"{secret} transmitted to provider"
    assert "[PAN_" in sent["documents"][0]["source"]["data"] and "[ACCOUNT_" in blob and "[EMAIL_" in blob
    assert sent["citations"] is True and sent["options"]["effort"] == "medium"
    body = r.json()
    assert body["abstained"] is False and PAN in body["answer"]  # restored only for our user
    assert body["citations"][0]["page_no"] == 1


def test_T011_no_transmission_to_unapproved_provider(app, online):
    a, eid = _setup(app)
    r = a.put("/v1/ai/settings", json={"allowed_providers": ["offline"]})
    assert r.status_code == 200 and r.json()["allowed_providers"] == ["offline"]
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much TDS was deducted?"})
    assert r.status_code == 200, r.text
    assert online["anthropic"].calls == [] and online["local"].calls == []
    assert r.json()["route"] == "offline" and "1,25,000.00" in r.json()["answer"]
    # Even an explicit route table cannot name a provider that is not approved.
    r = a.put("/v1/ai/routes", json={"tasks": {"ask": {"routes": ["anthropic", "offline"], "eval_scores": {"anthropic": 0.9}}},
                                     "reason": "try cloud"})
    assert r.status_code == 422 and "allowlist" in r.text


def test_T011_external_provider_requires_recorded_consent(app, online):
    a, eid = _setup(app, consent=False)
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much TDS was deducted?"})
    assert r.status_code == 200
    assert online["anthropic"].calls == [] and r.json()["route"] == "offline"
    accept_ai_terms(a)
    a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much TDS was deducted?"})
    assert len(online["anthropic"].calls) == 1


def test_T011_gateway_redacts_messages_system_and_documents_with_one_mapping(test_database, online):
    fid = uuid.uuid4()
    with tenant_session(fid) as db:
        from taxai.models import Firm
        db.add(Firm(id=fid, name="x", slug=f"x-{fid}", settings={"ai_consent": {"accepted": True}}))
    def reply(**kw):
        a_ph = kw["documents"][0]["source"]["data"]
        b_ph = kw["messages"][0]["content"][0]["text"].split()[-1]
        return AIResult(text=f"{a_ph} and {b_ph}", data={"who": b_ph}, model="m", citations=[{"cited_text": a_ph}])
    online["anthropic"].reply = reply
    with tenant_session(fid) as db:
        res = gateway.complete(fid, "explain", system="Firm PAN AAAAA1111A", db=db,
                               messages=[{"role": "user", "content": [{"type": "text", "text": "Client BBBBB2222B"}]}],
                               documents=[{"type": "document", "source": {"type": "text", "data": "AAAAA1111A"}}])
    sent = online["anthropic"].calls[0]
    assert "AAAAA1111A" not in repr(sent) and "BBBBB2222B" not in repr(sent)
    a_ph = sent["documents"][0]["source"]["data"]
    assert a_ph.startswith("[PAN_") and sent["system"] == f"Firm PAN {a_ph}"  # same value -> same placeholder
    assert sent["messages"][0]["content"][0]["text"] != f"Client {a_ph}"  # different value -> different placeholder
    assert res.text == "AAAAA1111A and BBBBB2222B" and res.data == {"who": "BBBBB2222B"}
    assert res.citations[0]["cited_text"] == "AAAAA1111A"


def test_redact_public_interface_backward_compatible():
    red, mapping = gateway.redact(f"PAN {PAN}, a/c {ACCT}, GSTIN 27ABCPK1234F1Z5, phone +91 9876543210")
    assert PAN not in red and ACCT not in red and "9876543210" not in red and "27ABCPK1234F1Z5" not in red
    assert gateway.restore(red, mapping) == f"PAN {PAN}, a/c {ACCT}, GSTIN 27ABCPK1234F1Z5, phone +91 9876543210"


# ---------------------------------------------------------------- F-052 switch, logging, settings, usage

def test_F052_ai_switch_off_blocks_every_ai_call(app, online):
    a, eid = _setup(app)
    assert a.patch("/v1/firm/settings", json={"ai_enabled": False}).status_code == 200
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much TDS was deducted?"})
    assert r.status_code == 403 and "disabled" in r.text
    r = a.post("/v1/research/ask", json={"question": "What is the 80C deduction limit?", "tax_year": "2025-26"})
    assert r.status_code == 403
    assert online["anthropic"].calls == []
    with tenant_session(U(a.firm_id)) as db:
        assert db.scalars(select(UsageEvent).where(UsageEvent.kind == "ai_call")).all() == []


def test_F052_metadata_only_logging_and_usage(app, online, caplog):
    a, eid = _setup(app)
    online["anthropic"].reply = _cited_reply
    caplog.set_level(logging.DEBUG)
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "What is the PAN of employee?"})
    assert r.status_code == 200
    logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "ai_call task=ask route=anthropic" in logs
    for secret in (PAN, ACCT, "Ravi Kumar", "Gross salary", "PAN of employee"):
        assert secret not in logs
    with tenant_session(U(a.firm_id)) as db:
        ev = db.scalars(select(UsageEvent).where(UsageEvent.kind == "ai_call")).one()
        assert ev.cost_micros == 6000 and ev.ref["route"] == "anthropic" and ev.ref["redactions"] >= 3
        assert PAN not in repr(ev.ref) and "Ravi" not in repr(ev.ref)
    u = a.get("/v1/ai/usage").json()
    assert u["totals"]["calls"] == 1 and u["totals"]["cost_micros"] == 6000
    assert u["by_task"]["ask"]["input_tokens"] == 1000 and u["by_route"]["anthropic"]["output_tokens"] == 100


def test_F052_documented_retention_access_deletion_consent_settings(app):
    a = new_firm(app)
    s = a.get("/v1/ai/settings").json()
    for k in ("provider_retention", "deletion", "consent", "access", "training", "logging"):
        assert s["data_handling"][k]
    assert s["consent"]["accepted"] is False and s["ai_enabled"] is True
    prep = invite(app, a, "preparer")
    assert prep.put("/v1/ai/settings", json={"accept_terms": True, "consent_version": "2026-11-v1"}).status_code == 403
    assert a.put("/v1/ai/settings", json={"accept_terms": True, "consent_version": "old"}).status_code == 422
    s = accept_ai_terms(a)
    assert s["consent"]["accepted"] is True and s["consent"]["by"] == a.user_id
    with tenant_session(U(a.firm_id)) as db:
        assert db.scalars(select(AuditEvent).where(AuditEvent.action == "ai.settings_changed")).first() is not None
    s = a.put("/v1/ai/settings", json={"accept_terms": False}).json()
    assert s["consent"]["accepted"] is False  # consent can be withdrawn


def test_F052_refusal_is_not_shown_as_an_answer(app, online):
    a, eid = _setup(app)
    online["anthropic"].reply = lambda **kw: AIResult(refused=True, model="claude-opus-5-5")
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "How much TDS was deducted?"})
    assert r.status_code == 503 and "declined" in r.text


# ---------------------------------------------------------------- AI-12 routing

def test_AI12_routing_table_lists_tasks_with_metadata(app):
    a = new_firm(app)
    t = a.get("/v1/ai/routes").json()
    for task in ("classify", "extract", "ocr_page", "explain", "ask", "memo", "research"):
        assert t["tasks"][task]["routes"][0]["provider"] == "anthropic"
        assert "eval_score" in t["tasks"][task]["routes"][0]
    assert t["tasks"]["classify"]["effort"] == "low" and t["tasks"]["research"]["effort"] == "high"
    for p in ("anthropic", "local", "offline"):
        assert {"quality", "cost", "latency", "privacy"} <= set(t["providers"][p])
    assert t["forced_offline"] is True  # tests never reach the network


def test_AI12_route_change_needs_allowlist_eval_evidence_reason_and_admin(app):
    a = new_firm(app)
    body = {"tasks": {"classify": {"routes": ["local", "offline"]}}, "reason": "privacy-sensitive firm"}
    assert a.put("/v1/ai/routes", json=body).status_code == 422  # local not approved yet
    a.put("/v1/ai/settings", json={"allowed_providers": ["local", "offline"]})
    r = a.put("/v1/ai/routes", json=body)
    assert r.status_code == 422 and "eval score" in r.text
    body["tasks"]["classify"]["eval_scores"] = {"local": 0.93}
    assert a.put("/v1/ai/routes", json={**body, "reason": ""}).status_code == 422
    prep = invite(app, a, "preparer")
    assert prep.put("/v1/ai/routes", json=body).status_code == 403
    r = a.put("/v1/ai/routes", json=body)
    assert r.status_code == 200, r.text
    cls = r.json()["tasks"]["classify"]
    assert [x["provider"] for x in cls["routes"]] == ["local", "offline"] and cls["routes"][0]["eval_score"] == 0.93
    with tenant_session(U(a.firm_id)) as db:
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "ai.routes_changed")).one()
        assert ev.meta["reason"] == "privacy-sensitive firm"


def test_AI12_gateway_follows_route_order_and_falls_through_on_failure(app, online):
    a, eid = _setup(app)
    a.put("/v1/ai/settings", json={"allowed_providers": ["anthropic", "local", "offline"]})
    r = a.put("/v1/ai/routes", json={"tasks": {"ask": {"routes": ["local", "anthropic", "offline"],
                                                       "eval_scores": {"local": 0.8}}}, "reason": "privacy first"})
    assert r.status_code == 200, r.text

    def down(**kw):
        raise AIProviderError("connection refused")
    online["local"].reply = down
    online["anthropic"].reply = _cited_reply
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "What is the PAN of employee?"})
    assert r.status_code == 200 and r.json()["route"] == "anthropic"
    assert len(online["local"].calls) == 1 and len(online["anthropic"].calls) == 1
    with tenant_session(U(a.firm_id)) as db:
        ev = db.scalars(select(UsageEvent).where(UsageEvent.kind == "ai_call")).one()
        assert ev.ref["attempts"] == [{"route": "local", "outcome": "AIProviderError"}]


def test_AI12_local_route_keeps_data_in_house_without_cloud_consent(app, online):
    a, eid = _setup(app, consent=False)
    a.put("/v1/ai/settings", json={"allowed_providers": ["local", "offline"]})
    a.put("/v1/ai/routes", json={"tasks": {"ask": {"routes": ["local", "offline"], "eval_scores": {"local": 0.7}}},
                                 "reason": "keep data local"})
    online["local"].reply = _cited_reply
    r = a.post(f"/v1/engagements/{eid}/ask", json={"question": "What is the PAN of employee?"})
    assert r.status_code == 200 and r.json()["route"] == "local"
    assert online["anthropic"].calls == []
