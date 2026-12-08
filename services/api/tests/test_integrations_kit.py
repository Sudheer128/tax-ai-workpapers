"""Shared helpers for the INTEG test files (no tests here). Everything is synthetic; no network."""
import uuid

import httpx
import pytest

from helpers import give_consent, new_engagement, new_firm


def upload(actor, engagement_id: str, filename: str, data: bytes, mime: str = "application/octet-stream") -> dict:
    r = actor.post(f"/v1/engagements/{engagement_id}/documents", files=[("files", (filename, data, mime))])
    assert r.status_code == 200, r.text
    res = r.json()["results"][0]
    assert res["ok"], res
    return res["document"]


def setup_firm(app, client_name: str = "Ravi Kumar", pan: str = "ABCPK1234F"):
    admin = new_firm(app)
    cl = admin.post("/v1/clients", json={"name": client_name, "pan": pan}).json()
    give_consent(admin, cl["id"])
    eng = admin.post("/v1/engagements", json={"client_id": cl["id"], "name": "ITR 2025-26", "financial_year": "2025-26"})
    assert eng.status_code == 201, eng.text
    return admin, cl, eng.json()


class FakeServer:
    """Minimal programmable HTTP server for httpx.MockTransport. Routes: (METHOD, url-prefix) -> handler; the longest prefix wins."""

    def __init__(self):
        self.routes: list[tuple[str, str, object]] = []
        self.requests: list[httpx.Request] = []

    def add(self, method: str, prefix: str, fn):
        self.routes.insert(0, (method, prefix, fn))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        hits = [(len(p), fn) for m, p, fn in self.routes if m == request.method and url.startswith(p)]
        if hits:  # longest matching prefix wins
            return max(hits, key=lambda h: h[0])[1](request)
        return httpx.Response(599, json={"error": f"no fake route for {request.method} {url}"})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


@pytest.fixture
def fake_server():
    from taxai.integrations import config
    srv = FakeServer()
    config.set_transport(srv.transport())
    yield srv
    config.set_transport(None)


def integ_env(monkeypatch, **values):
    """Set INTEG settings for one test (settings object is cached)."""
    from taxai.integrations.config import integ_settings
    s = integ_settings()
    for k, v in values.items():
        monkeypatch.setattr(s, k, v)
    return s


__all__ = ["upload", "setup_firm", "FakeServer", "fake_server", "integ_env", "new_engagement", "new_firm", "uuid"]
