"""Shared test helpers: create firms/users with MFA, engagements, sample files."""
import uuid

import pyotp
from fastapi.testclient import TestClient


class Actor:
    """An authenticated API caller (bearer token; no shared cookies between actors)."""

    def __init__(self, app, token: str, firm_id: str, user_id: str | None = None, totp: str | None = None):
        self.http = TestClient(app)
        self.token, self.firm_id, self.user_id, self.totp = token, firm_id, user_id, totp

    def _h(self, kw):
        kw.setdefault("headers", {})["Authorization"] = f"Bearer {self.token}"
        return kw

    def get(self, url, **kw):
        return self.http.get(url, **self._h(kw))

    def post(self, url, **kw):
        return self.http.post(url, **self._h(kw))

    def patch(self, url, **kw):
        return self.http.patch(url, **self._h(kw))

    def put(self, url, **kw):
        return self.http.put(url, **self._h(kw))

    def delete(self, url, **kw):
        return self.http.delete(url, **self._h(kw))


def _enroll_mfa(app, token: str) -> str:
    http = TestClient(app)
    h = {"Authorization": f"Bearer {token}"}
    r = http.post("/v1/auth/mfa/setup", headers=h)
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = http.post("/v1/auth/mfa/enable", headers=h, json={"code": pyotp.TOTP(secret).now()})
    assert r.status_code == 200, r.text
    return secret


def new_firm(app, name: str = "Test & Co") -> Actor:
    http = TestClient(app)
    email = f"admin-{uuid.uuid4().hex[:8]}@example.com"
    r = http.post("/v1/auth/signup", json={"firm_name": name, "name": "Admin", "email": email, "password": "correct-horse-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    secret = _enroll_mfa(app, body["token"])
    a = Actor(app, body["token"], body["firm_id"], totp=secret)
    a.email = email
    a.user_id = a.get("/v1/auth/me").json()["user"]["id"]
    return a


def invite(app, admin: Actor, role: str, client_id: str | None = None) -> Actor:
    email = f"{role}-{uuid.uuid4().hex[:8]}@example.com"
    r = admin.post("/v1/auth/invitations", json={"email": email, "role": role, "client_id": client_id})
    assert r.status_code == 200, r.text
    http = TestClient(app)
    r = http.post("/v1/auth/accept-invite", json={"token": r.json()["token"], "name": role.title(), "password": "correct-horse-2"})
    assert r.status_code == 200, r.text
    body = r.json()
    secret = _enroll_mfa(app, body["token"]) if body["mfa_enroll_required"] else None
    a = Actor(app, body["token"], body["firm_id"], totp=secret)
    a.email = email
    a.user_id = a.get("/v1/auth/me").json()["user"]["id"]
    return a


def give_consent(actor: Actor, client_id: str) -> None:
    """Client data consent (the upload trust gate); tests that need it missing call the API without this."""
    r = actor.post(f"/v1/clients/{client_id}/data-consent", json={"accept": True, "statement_version": "2026-12-v1"})
    assert r.status_code == 200 and r.json()["accepted"], r.text


def new_engagement(actor: Actor, fy: str = "2025-26", client_name: str = "Ravi Kumar") -> dict:
    cl = actor.post("/v1/clients", json={"name": client_name, "pan": "ABCPK1234F"}).json()
    give_consent(actor, cl["id"])
    eng = actor.post("/v1/engagements", json={"client_id": cl["id"], "name": f"ITR {fy}", "financial_year": fy})
    assert eng.status_code == 201, eng.text
    return {"client": cl, "engagement": eng.json()}


def make_pdf(lines: list[str]) -> bytes:
    import pymupdf as fitz
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=10)
        y += 14
    return doc.tobytes()


_explicit_checklist_ids: set[str] = set()


def clear_auto_checklist(db, engagement_id) -> None:
    """Remove checklist items auto-seeded on engagement creation (PLATFORM hook), keeping
    items a test created explicitly, so tests can build an exact checklist."""
    from sqlalchemy import delete
    from taxai.models import ChecklistItem
    q = delete(ChecklistItem).where(ChecklistItem.engagement_id == engagement_id)
    if _explicit_checklist_ids:
        q = q.where(ChecklistItem.id.not_in([uuid.UUID(i) for i in _explicit_checklist_ids]))
    db.execute(q)


def mark_explicit_checklist(item_id) -> None:
    _explicit_checklist_ids.add(str(item_id))
