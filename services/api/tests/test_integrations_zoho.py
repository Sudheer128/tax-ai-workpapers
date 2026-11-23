"""F-046 Zoho Books: OAuth (India DC, read-only scopes, encrypted tokens), read-only sync into Transactions,
sync logs that reconcile ("Permission-scoped read and reconciled sync logs"). Fake Zoho via httpx.MockTransport."""
import json
import uuid
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select

from taxai.db import tenant_session
from taxai.integrations.models import ZohoConnection
from taxai.models import Transaction
from taxai.security import decrypt_str
from test_integrations_kit import fake_server, integ_env, setup_firm  # noqa: F401

ACC = "https://accounts.zoho.in"
API = "https://www.zohoapis.in/books/v3"


class FakeZoho:
    def __init__(self, srv, scope="ZohoBooks.settings.READ ZohoBooks.banking.READ ZohoBooks.accountants.READ"):
        self.access = "1000.access-1"
        self.refreshes = 0
        self.fail_journals = False
        self.scope = scope
        srv.add("POST", f"{ACC}/oauth/v2/token", self.token)
        srv.add("GET", f"{API}/organizations", lambda r: self.auth(r) or httpx.Response(200, json={
            "code": 0, "message": "success", "organizations": [{"organization_id": "60001", "name": "Synthetic Traders"}]}))
        srv.add("GET", f"{API}/bankaccounts", lambda r: self.auth(r) or httpx.Response(200, json={
            "code": 0, "bankaccounts": [{"account_id": "acc-1", "account_name": "HDFC Current", "account_type": "bank"}],
            "page_context": {"page": 1, "has_more_page": False}}))
        srv.add("GET", f"{API}/banktransactions", self.bank)
        srv.add("GET", f"{API}/journals", self.journals)

    def auth(self, r):
        if r.headers.get("authorization") != f"Zoho-oauthtoken {self.access}":
            return httpx.Response(401, json={"code": 57, "message": "You are not authorized to perform this operation"})
        assert r.url.params.get("organization_id", "60001") == "60001"
        return None

    def token(self, r):
        form = parse_qs(r.content.decode())
        assert form["client_id"] == ["cid"] and form["client_secret"] == ["csecret"]
        if form["grant_type"] == ["authorization_code"]:
            if form["code"] != ["good-code"]:
                return httpx.Response(200, json={"error": "invalid_code"})
            return httpx.Response(200, json={"access_token": self.access, "refresh_token": "1000.refresh-1",
                                             "scope": self.scope, "api_domain": "https://www.zohoapis.in",
                                             "token_type": "Bearer", "expires_in": 3600})
        assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["1000.refresh-1"]
        self.refreshes += 1
        self.access = f"1000.access-{self.refreshes + 1}"
        return httpx.Response(200, json={"access_token": self.access, "api_domain": "https://www.zohoapis.in",
                                         "token_type": "Bearer", "expires_in": 3600})

    def bank(self, r):
        if (resp := self.auth(r)):
            return resp
        page = int(r.url.params["page"])
        rows = {1: [{"transaction_id": "bt-1", "date": "2025-04-03", "amount": 25000.0, "debit_or_credit": "credit",
                     "transaction_type": "expense", "reference_number": "CHQ123", "description": "Rent April", "payee": "Landlord"},
                    {"transaction_id": "bt-2", "date": "2025-04-05", "amount": 123456.78, "debit_or_credit": "debit",
                     "transaction_type": "deposit", "reference_number": "NEFT1", "description": "Customer receipt"}],
                2: [{"transaction_id": "bt-3", "date": "2025-05-01", "amount": 0.5, "debit_or_credit": "credit",
                     "transaction_type": "expense", "description": "Bank charges"},
                    {"transaction_id": "bt-old", "date": "2024-12-01", "amount": 99.0, "debit_or_credit": "credit",
                     "description": "previous year (outside FY)"}]}[page]
        return httpx.Response(200, content=json.dumps({"code": 0, "banktransactions": rows,
                                                       "page_context": {"page": page, "per_page": 200, "has_more_page": page == 1}}))

    def journals(self, r):
        if (resp := self.auth(r)):
            return resp
        if self.fail_journals:
            return httpx.Response(500, json={"code": 1, "message": "internal error"})
        if r.url.path.endswith("/journals"):
            return httpx.Response(200, json={"code": 0, "journals": [{"journal_id": "j-1", "journal_date": "2025-06-30",
                                                                      "entry_number": "JE-1", "total": 5000.0}],
                                             "page_context": {"page": 1, "has_more_page": False}})
        return httpx.Response(200, json={"code": 0, "journal": {
            "journal_id": "j-1", "journal_date": "2025-06-30", "entry_number": "JE-1", "notes": "Depreciation",
            "line_items": [{"line_id": "l1", "account_id": "a1", "account_name": "Depreciation", "debit_or_credit": "debit", "amount": 5000.0},
                           {"line_id": "l2", "account_id": "a2", "account_name": "Accumulated Depreciation", "debit_or_credit": "credit", "amount": 5000.0}]}})


@pytest.fixture
def zoho(monkeypatch, fake_server):  # noqa: F811
    integ_env(monkeypatch, zoho_client_id="cid", zoho_client_secret="csecret",
              zoho_redirect_uri="https://api.example.in/v1/integrations/zoho/callback")
    return FakeZoho(fake_server)


def _connect(admin):
    r = admin.get("/v1/integrations/zoho/connect")
    assert r.status_code == 200, r.text
    url = urlparse(r.json()["authorize_url"])
    q = parse_qs(url.query)
    return url, q


def _callback(admin, state, code="good-code", server=ACC):
    return admin.http.get("/v1/integrations/zoho/callback", follow_redirects=False,
                          params={"code": code, "state": state, "location": "in", "accounts-server": server})


def test_F046_connect_uses_india_dc_and_read_only_scopes(app, zoho):
    admin, cl, eng = setup_firm(app)
    url, q = _connect(admin)
    assert f"{url.scheme}://{url.netloc}" == ACC and url.path == "/oauth/v2/auth"
    scopes = q["scope"][0].split(",")
    assert scopes and all(s.startswith("ZohoBooks.") and s.endswith(".READ") for s in scopes)
    assert q["access_type"] == ["offline"] and q["redirect_uri"] == ["https://api.example.in/v1/integrations/zoho/callback"]


def test_F046_callback_stores_encrypted_tokens_and_state_is_single_use(app, zoho):
    admin, cl, eng = setup_firm(app)
    _, q = _connect(admin)
    state = q["state"][0]
    r = _callback(admin, state)
    assert r.status_code == 303 and r.headers["location"].endswith("zoho=connected")
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        conn = db.scalar(select(ZohoConnection))
        assert "access-1" not in conn.access_token_enc and decrypt_str(conn.access_token_enc) == "1000.access-1"
        assert decrypt_str(conn.refresh_token_enc) == "1000.refresh-1"
        assert conn.organizations == [{"organization_id": "60001", "name": "Synthetic Traders"}]
    st = admin.get("/v1/integrations/zoho").json()
    assert st["connected"] and "token" not in json.dumps(st).lower().replace("scopes", "")
    assert _callback(admin, state).status_code == 400  # replayed state
    assert any(c["source"] == "zoho" and c["active"] for c in admin.get("/v1/integrations/consents").json())


def test_F046_callback_rejects_tampered_state_foreign_dc_and_write_scopes(app, monkeypatch, fake_server):
    integ_env(monkeypatch, zoho_client_id="cid", zoho_client_secret="csecret")
    FakeZoho(fake_server, scope="ZohoBooks.banking.READ ZohoBooks.banking.CREATE")
    admin, cl, eng = setup_firm(app)
    _, q = _connect(admin)
    state = q["state"][0]
    assert _callback(admin, state[:-2] + "xx").status_code == 400
    assert _callback(admin, state, server="https://accounts.zoho.com").status_code == 400
    _, q = _connect(admin)
    r = _callback(admin, q["state"][0])
    assert r.status_code == 400 and "read-only" in r.text
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        assert db.scalar(select(ZohoConnection)) is None


def _connected(app):
    admin, cl, eng = setup_firm(app)
    _, q = _connect(admin)
    assert _callback(admin, q["state"][0]).status_code == 303
    return admin, eng


def test_F046_sync_is_read_only_and_reconciles(app, zoho, fake_server):  # noqa: F811
    admin, eng = _connected(app)
    r = admin.post(f"/v1/engagements/{eng['id']}/zoho/sync", json={})
    assert r.status_code == 200, r.text
    log = r.json()
    assert log["status"] == "done" and log["reconciled"] is True
    c, t = log["counts"], log["totals"]
    assert c["bank_transactions_fetched"] == 3 and c["journal_lines_fetched"] == 2 and c["created"] == 5
    assert t["fetched_dr_paise"] == 12345678 + 500000 and t["fetched_cr_paise"] == 2500000 + 50 + 500000
    assert t["created_dr_paise"] == t["fetched_dr_paise"] and t["created_cr_paise"] == t["fetched_cr_paise"]
    assert all(req.method == "GET" for req in fake_server.requests if "zohoapis" in str(req.url))  # never writes
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        txns = db.scalars(select(Transaction).where(Transaction.engagement_id == uuid.UUID(eng["id"]))
                          .order_by(Transaction.row_index)).all()
        assert all(str(x.document_id) == log["document_id"] for x in txns)
        rent = next(x for x in txns if x.extra["zoho_id"] == "banktxn:bt-1")
        assert (rent.amount_paise, rent.direction, rent.reference, rent.account_code) == (2500000, "cr", "CHQ123", "HDFC Current")
        assert rent.extra["provenance"]["document_path"] == "banktransactions[0]"
        assert not any(x.extra["zoho_id"] == "banktxn:bt-old" for x in txns)  # outside FY
    doc = admin.get(f"/v1/documents/{log['document_id']}").json()
    assert doc["source"] == "zoho" and doc["original_filename"].endswith(".json")
    # Second sync: nothing duplicated, still reconciled.
    again = admin.post(f"/v1/engagements/{eng['id']}/zoho/sync", json={}).json()
    assert again["counts"]["created"] == 0 and again["counts"]["skipped_existing"] == 5 and again["reconciled"]
    assert len(admin.get(f"/v1/engagements/{eng['id']}/zoho/syncs").json()) == 2


def test_F046_expired_token_is_refreshed(app, zoho):
    admin, eng = _connected(app)
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        conn = db.scalar(select(ZohoConnection))
        conn.access_expires_at = conn.access_expires_at - timedelta(hours=2)
    r = admin.post(f"/v1/engagements/{eng['id']}/zoho/sync", json={"include": ["bank"]})
    assert r.status_code == 200 and r.json()["reconciled"]
    assert zoho.refreshes == 1
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        assert decrypt_str(db.scalar(select(ZohoConnection)).access_token_enc) == "1000.access-2"


def test_F046_api_failure_logs_and_writes_nothing(app, zoho):
    admin, eng = _connected(app)
    zoho.fail_journals = True
    r = admin.post(f"/v1/engagements/{eng['id']}/zoho/sync", json={})
    assert r.status_code == 502
    log = r.json()
    assert log["status"] == "failed" and not log["reconciled"] and "HTTP 500" in log["errors"][0]["error"]
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        assert db.scalars(select(Transaction).where(Transaction.engagement_id == uuid.UUID(eng["id"]))).first() is None
    assert admin.get(f"/v1/engagements/{eng['id']}/zoho/syncs").json()[0]["status"] == "failed"


def test_F046_not_configured_or_not_connected(app, monkeypatch, fake_server):  # noqa: F811
    integ_env(monkeypatch, zoho_client_id=None, zoho_client_secret=None)
    admin, cl, eng = setup_firm(app)
    assert admin.get("/v1/integrations/zoho/connect").status_code == 503
    assert admin.post(f"/v1/engagements/{eng['id']}/zoho/sync", json={}).status_code == 409


def test_F046_disconnect_revokes(app, zoho):
    admin, eng = _connected(app)
    assert admin.delete("/v1/integrations/zoho").status_code == 200
    assert admin.get("/v1/integrations/zoho").json()["connected"] is False
    assert admin.post(f"/v1/engagements/{eng['id']}/zoho/sync", json={}).status_code == 409
    assert not any(c["source"] == "zoho" and c["active"] for c in admin.get("/v1/integrations/consents").json())
