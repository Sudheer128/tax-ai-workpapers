"""F-048 webhooks and public API: hashed API keys with scopes, /v1/public/api/*, Idempotency-Key stored in DB,
per-client Redis token-bucket rate limits (graceful when Redis is down), HMAC-signed webhooks with retries through
taxai.jobs and a delivery log ("Idempotency, retries and rate limits tested")."""
import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from helpers import invite, make_pdf
from taxai import jobs
from taxai.config import get_settings
from taxai.db import tenant_session
from taxai.hooks import fire
from taxai.integrations import public, webhooks
from taxai.integrations.models import ApiClient, ApiIdempotency, WebhookDelivery
from taxai.models import Document, JobRun, ReconRun, Workpaper
from taxai.security import token_hash
from test_integrations_kit import fake_server, setup_firm, upload  # noqa: F401

ALL = ["engagements:read", "documents:read", "documents:write", "transactions:read", "workpapers:read"]


def _key(admin, scopes=ALL, rate=None):
    body = {"name": "Partner app", "scopes": scopes}
    if rate:
        body["rate_limit_per_minute"] = rate
    r = admin.post("/v1/api-clients", json=body)
    assert r.status_code == 201, r.text
    return r.json()


class Api:
    def __init__(self, app, key):
        self.http, self.h = TestClient(app), {"Authorization": f"Bearer {key}"}

    def get(self, path, **kw):
        return self.http.get(f"/v1/public/api{path}", headers={**self.h, **kw.pop("headers", {})}, **kw)

    def post(self, path, **kw):
        return self.http.post(f"/v1/public/api{path}", headers={**self.h, **kw.pop("headers", {})}, **kw)


# ---------------------------------------------------------------- API keys & scopes

def test_F048_api_keys_hashed_admin_only_and_shown_once(app):
    admin, cl, eng = setup_firm(app)
    preparer = invite(app, admin, "preparer")
    assert preparer.post("/v1/api-clients", json={"name": "x", "scopes": ["engagements:read"]}).status_code == 403
    assert admin.post("/v1/api-clients", json={"name": "x", "scopes": ["delete:everything"]}).status_code == 422
    k = _key(admin)
    assert k["api_key"].startswith("txk_") and k["key_prefix"] == k["api_key"][:12]
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        row = db.get(ApiClient, uuid.UUID(k["id"]))
        assert row.token_hash == token_hash(k["api_key"]) and k["api_key"] not in json.dumps(row.scopes)
    listed = admin.get("/v1/api-clients").json()
    assert "api_key" not in listed[0] and listed[0]["key_prefix"] == k["key_prefix"]


def test_F048_public_read_endpoints_respect_scopes_and_tenancy(app):
    admin, cl, eng = setup_firm(app)
    doc = upload(admin, eng["id"], "a.pdf", make_pdf(["hello"]), "application/pdf")
    fid = uuid.UUID(admin.firm_id)
    with tenant_session(fid) as db:
        wp = Workpaper(firm_id=fid, engagement_id=uuid.UUID(eng["id"]), template_code="itr-basic", template_version="1")
        db.add(wp)
        db.flush()
        wp_id = str(wp.id)
    api = Api(app, _key(admin)["api_key"])
    assert [e["id"] for e in api.get("/engagements").json()] == [eng["id"]]
    assert api.get(f"/engagements/{eng['id']}").json()["financial_year"] == "2025-26"
    assert [d["id"] for d in api.get(f"/engagements/{eng['id']}/documents").json()] == [doc["id"]]
    assert api.get(f"/documents/{doc['id']}").json()["original_filename"] == "a.pdf"
    assert api.get(f"/engagements/{eng['id']}/transactions").json() == []
    assert api.get(f"/engagements/{eng['id']}/workpapers").json()[0]["id"] == wp_id
    assert api.get(f"/workpapers/{wp_id}").json()["status"] == "draft"
    narrow = Api(app, _key(admin, ["engagements:read"])["api_key"])
    assert narrow.get("/engagements").status_code == 200
    assert narrow.get(f"/engagements/{eng['id']}/documents").status_code == 403
    assert narrow.post(f"/engagements/{eng['id']}/documents", files={"file": ("b.pdf", make_pdf(["b"]))}).status_code == 403
    # Another firm's key sees nothing of this firm.
    other_admin, _, _ = setup_firm(app)
    foreign = Api(app, _key(other_admin)["api_key"])
    assert eng["id"] not in [e["id"] for e in foreign.get("/engagements").json()]
    assert foreign.get(f"/engagements/{eng['id']}").status_code == 404
    assert foreign.get(f"/documents/{doc['id']}").status_code == 404
    # Bad, missing and revoked keys.
    assert Api(app, "txk_" + "x" * 43).get("/engagements").status_code == 401
    assert TestClient(app).get("/v1/public/api/engagements").status_code == 401
    k = _key(admin)
    admin.delete(f"/v1/api-clients/{k['id']}")
    assert Api(app, k["api_key"]).get("/engagements").status_code == 401
    # Session tokens are not API keys.
    assert TestClient(app).get("/v1/public/api/engagements", headers={"Authorization": f"Bearer {admin.token}"}).status_code == 401


# ---------------------------------------------------------------- idempotency

def test_F048_upload_idempotency_key_replays_and_detects_misuse(app):
    admin, cl, eng = setup_firm(app)
    api = Api(app, _key(admin)["api_key"])
    pdf = make_pdf(["Form 16 via API"])
    h = {"Idempotency-Key": "order-123"}
    r1 = api.post(f"/engagements/{eng['id']}/documents", files={"file": ("f16.pdf", pdf, "application/pdf")}, headers=h)
    assert r1.status_code == 201, r1.text
    r2 = api.post(f"/engagements/{eng['id']}/documents", files={"file": ("f16.pdf", pdf, "application/pdf")}, headers=h)
    assert r2.status_code == 201 and r2.headers["idempotent-replayed"] == "true"
    assert r2.json() == r1.json()
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        docs = db.scalars(select(Document).where(Document.engagement_id == uuid.UUID(eng["id"]))).all()
        assert len(docs) == 1 and docs[0].source == "api"
        rec = db.scalar(select(ApiIdempotency).where(ApiIdempotency.key == "order-123"))
        assert rec.status_code == 201 and rec.response["document"]["id"] == docs[0].id.__str__()
    r3 = api.post(f"/engagements/{eng['id']}/documents", files={"file": ("other.pdf", make_pdf(["x"]), "application/pdf")},
                  headers=h)
    assert r3.status_code == 422 and "different request" in r3.text
    # Without a key, a retry is a new request (core flags it as an exact duplicate, never processed twice).
    r4 = api.post(f"/engagements/{eng['id']}/documents", files={"file": ("f16.pdf", pdf, "application/pdf")})
    assert r4.status_code == 201 and r4.json()["document"]["status"] == "duplicate"
    # Keys are per API client: another client may reuse the same key string.
    api2 = Api(app, _key(admin)["api_key"])
    r5 = api2.post(f"/engagements/{eng['id']}/documents", files={"file": ("n.pdf", make_pdf(["n"]), "application/pdf")}, headers=h)
    assert r5.status_code == 201 and "idempotent-replayed" not in r5.headers
    bad = api.post(f"/engagements/{eng['id']}/documents", files={"file": ("v.txt", b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*")},
                   headers={"Idempotency-Key": "virus"})
    assert bad.status_code == 422
    again = api.post(f"/engagements/{eng['id']}/documents", files={"file": ("v.txt", b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*")},
                     headers={"Idempotency-Key": "virus"})
    assert again.status_code == 422 and again.headers["idempotent-replayed"] == "true"


# ---------------------------------------------------------------- rate limits

def test_F048_rate_limit_token_bucket(app):
    admin, cl, eng = setup_firm(app)
    api = Api(app, _key(admin, rate=3)["api_key"])
    codes = [api.get("/engagements") for _ in range(4)]
    assert [r.status_code for r in codes] == [200, 200, 200, 429]
    assert codes[0].headers["x-ratelimit-limit"] == "3" and codes[0].headers["x-ratelimit-remaining"] == "2"
    assert int(codes[3].headers["retry-after"]) >= 1
    # Buckets are per client: a second client is unaffected.
    assert Api(app, _key(admin, rate=3)["api_key"]).get("/engagements").status_code == 200


def test_F048_rate_limit_degrades_gracefully_without_redis(app, monkeypatch):
    import redis
    admin, cl, eng = setup_firm(app)
    api = Api(app, _key(admin, rate=1)["api_key"])
    monkeypatch.setattr(public, "_redis_conn", redis.Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2, socket_timeout=0.2))
    rs = [api.get("/engagements") for _ in range(3)]
    assert all(r.status_code == 200 for r in rs)
    assert rs[0].headers["x-ratelimit-status"] == "degraded"


# ---------------------------------------------------------------- webhooks

def _hook(admin, events, url="https://hooks.partner.example/taxai"):
    r = admin.post("/v1/webhooks", json={"url": url, "events": events})
    assert r.status_code == 201, r.text
    return r.json()


def test_F048_webhook_url_validation_and_admin_only(app):
    admin, cl, eng = setup_firm(app)
    for url in ["http://hooks.partner.example/x", "https://127.0.0.1/x", "https://10.1.2.3/x", "https://localhost/x",
                "https://169.254.169.254/latest", "ftp://x.example"]:
        assert admin.post("/v1/webhooks", json={"url": url, "events": ["ping"]}).status_code == 422, url
    assert admin.post("/v1/webhooks", json={"url": "https://a.example/x", "events": ["nope"]}).status_code == 422
    preparer = invite(app, admin, "preparer")
    assert preparer.post("/v1/webhooks", json={"url": "https://a.example/x", "events": ["ping"]}).status_code == 403
    w = _hook(admin, ["ping"])
    assert w["secret"].startswith("whsec_") and "secret" not in admin.get("/v1/webhooks").json()[0]


def test_F048_document_processed_webhook_signed_and_logged(app, fake_server):  # noqa: F811
    admin, cl, eng = setup_firm(app)
    received = []
    fake_server.add("POST", "https://hooks.partner.example/", lambda r: (received.append(r), httpx.Response(204))[1])
    w = _hook(admin, ["document.processed"])
    _hook(admin, ["recon.completed"], url="https://other.partner.example/x")  # not subscribed to documents
    doc = upload(admin, eng["id"], "a.pdf", make_pdf(["webhook test"]), "application/pdf")
    assert len(received) == 1
    req = received[0]
    body = req.content
    assert webhooks.verify(w["secret"], req.headers["x-taxai-signature"], body)
    assert not webhooks.verify(w["secret"], req.headers["x-taxai-signature"], body + b" ")
    assert not webhooks.verify("whsec_wrong", req.headers["x-taxai-signature"], body)
    evt = json.loads(body)
    assert evt["type"] == "document.processed" and evt["data"]["document_id"] == doc["id"]
    assert req.headers["x-taxai-event"] == "document.processed" and "hello" not in body.decode()
    log = admin.get(f"/v1/webhooks/{w['id']}/deliveries").json()
    assert len(log) == 1 and log[0]["status"] == "delivered" and log[0]["attempts"] == 1
    assert log[0]["attempt_log"][0]["status_code"] == 204 and log[0]["event_id"] == evt["id"]


def test_F048_recon_and_workpaper_events(app, fake_server):  # noqa: F811
    admin, cl, eng = setup_firm(app)
    got = []
    fake_server.add("POST", "https://hooks.partner.example/", lambda r: (got.append(json.loads(r.content)), httpx.Response(200))[1])
    _hook(admin, ["recon.completed", "workpaper.status_changed"])
    fid, eid = uuid.UUID(admin.firm_id), uuid.UUID(eng["id"])
    with tenant_session(fid) as db:
        run = ReconRun(firm_id=fid, engagement_id=eid, kind="bank_vs_books", rule_pack="IN-TEST@1", engine_version="1",
                       input_hash="a" * 64, summary={"matched": 3, "exceptions": 1})
        db.add(run)
        db.flush()
        fire("recon_completed", db, run)
        wp = Workpaper(firm_id=fid, engagement_id=eid, template_code="itr", template_version="1", status="approved")
        db.add(wp)
        db.flush()
        fire("workpaper_status_changed", db, wp)
    assert [g["type"] for g in got] == ["recon.completed", "workpaper.status_changed"]
    assert got[0]["data"]["summary"] == {"matched": 3, "exceptions": 1} and got[1]["data"]["status"] == "approved"


class FakeQueue:
    def __init__(self):
        self.pushed, self.delayed = [], []

    def lpush(self, q, item):
        self.pushed.append(json.loads(item))

    def zadd(self, q, mapping):
        for k, v in mapping.items():
            self.delayed.append((json.loads(k), v))


@pytest.fixture
def queued_jobs(monkeypatch):
    """Run jobs like the production worker (not inline): retries are re-queued with backoff by taxai.jobs."""
    q = FakeQueue()
    monkeypatch.setattr(get_settings(), "jobs_inline", False)
    monkeypatch.setattr(jobs, "_redis", lambda: q)
    return q


def _emit_ping(admin, sub_id):
    fid = uuid.UUID(admin.firm_id)
    with tenant_session(fid) as db:
        d = webhooks.emit(db, fid, "ping", {"n": 1}, only=uuid.UUID(sub_id))[0]
        return d.id


def test_F048_webhook_retries_through_jobs_with_backoff(app, fake_server, queued_jobs):  # noqa: F811
    admin, cl, eng = setup_firm(app)
    replies = [httpx.Response(500), httpx.Response(200)]
    fake_server.add("POST", "https://hooks.partner.example/", lambda r: replies.pop(0))
    w = _hook(admin, ["ping"])
    did = _emit_ping(admin, w["id"])
    msg = queued_jobs.pushed.pop()
    job_id, fid = uuid.UUID(msg["job_id"]), uuid.UUID(msg["firm_id"])
    assert jobs.run_job(job_id, fid) == "failed"
    assert queued_jobs.delayed and queued_jobs.delayed[0][1] > 0  # scheduled retry with backoff
    with tenant_session(fid) as db:
        assert db.get(JobRun, job_id).status == "queued"
        d = db.get(WebhookDelivery, did)
        assert d.status == "retrying" and d.attempts == 1 and d.last_status_code == 500
    assert jobs.run_job(job_id, fid) == "done"  # the worker picks the delayed retry
    with tenant_session(fid) as db:
        d = db.get(WebhookDelivery, did)
        assert d.status == "delivered" and d.attempts == 2
        assert [a["status_code"] for a in d.attempt_log] == [500, 200]


def test_F048_webhook_gives_up_after_max_attempts_then_manual_redeliver(app, fake_server, queued_jobs, monkeypatch):  # noqa: F811
    admin, cl, eng = setup_firm(app)
    state = {"down": True}

    def handler(r):
        if state["down"]:
            raise httpx.ConnectError("connection refused")
        return httpx.Response(202)

    fake_server.add("POST", "https://hooks.partner.example/", handler)
    w = _hook(admin, ["ping"])
    did = _emit_ping(admin, w["id"])
    msg = queued_jobs.pushed.pop()
    job_id, fid = uuid.UUID(msg["job_id"]), uuid.UUID(msg["firm_id"])
    for _ in range(jobs.MAX_ATTEMPTS):
        assert jobs.run_job(job_id, fid) == "failed"
    assert len(queued_jobs.delayed) == jobs.MAX_ATTEMPTS - 1
    with tenant_session(fid) as db:
        assert db.get(JobRun, job_id).status == "failed"
        d = db.get(WebhookDelivery, did)
        assert d.status == "failed" and d.attempts == jobs.MAX_ATTEMPTS and "ConnectError" in d.last_error
    # Back to inline execution: a manual redelivery succeeds and is logged.
    monkeypatch.setattr(get_settings(), "jobs_inline", True)
    state["down"] = False
    r = admin.post(f"/v1/webhooks/deliveries/{did}/redeliver")
    assert r.status_code == 202
    log = admin.get(f"/v1/webhooks/{w['id']}/deliveries").json()[0]
    assert log["status"] == "delivered" and log["attempts"] == jobs.MAX_ATTEMPTS + 1
    assert admin.post(f"/v1/webhooks/deliveries/{did}/redeliver").status_code == 409


def test_F048_disabled_webhook_not_called(app, fake_server):  # noqa: F811
    admin, cl, eng = setup_firm(app)
    calls = []
    fake_server.add("POST", "https://hooks.partner.example/", lambda r: (calls.append(r), httpx.Response(200))[1])
    w = _hook(admin, ["*"])
    assert admin.post(f"/v1/webhooks/{w['id']}/test").status_code == 202
    assert len(calls) == 1 and json.loads(calls[0].content)["type"] == "ping"
    admin.delete(f"/v1/webhooks/{w['id']}")
    upload(admin, eng["id"], "a.pdf", make_pdf(["after disable"]), "application/pdf")
    assert len(calls) == 1
    assert admin.post(f"/v1/webhooks/{w['id']}/test").status_code == 409


def test_F048_integration_records_are_tenant_isolated(app, fake_server, monkeypatch):  # noqa: F811
    from test_integrations_kit import integ_env
    integ_env(monkeypatch, inbound_webhook_secret="s3", inbound_email_domain="in.taxai.test")
    fake_server.add("POST", "https://hooks.partner.example/", lambda r: httpx.Response(200))
    a, _, eng_a = setup_firm(app)
    b, _, eng_b = setup_firm(app)
    w = _hook(a, ["ping"])
    _key(a)
    a.post(f"/v1/webhooks/{w['id']}/test")
    did = a.get(f"/v1/webhooks/{w['id']}/deliveries").json()[0]["id"]
    a.get(f"/v1/engagements/{eng_a['id']}/inbox-address")
    assert b.get("/v1/webhooks").json() == [] and b.get("/v1/api-clients").json() == []
    assert b.get(f"/v1/webhooks/{w['id']}/deliveries").status_code == 404
    assert b.post(f"/v1/webhooks/deliveries/{did}/redeliver").status_code == 404
    assert b.get(f"/v1/engagements/{eng_a['id']}/inbox-address").status_code == 404
    assert b.get(f"/v1/engagements/{eng_a['id']}/exports/transactions.csv").status_code == 404
    assert not any(c["engagement_id"] == eng_a["id"] for c in b.get("/v1/integrations/consents").json())
