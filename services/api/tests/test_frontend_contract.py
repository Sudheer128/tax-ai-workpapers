"""Regression tests for backend bugs found while wiring the web/mobile apps to the real API."""
import uuid

from sqlalchemy import select

from helpers import new_firm
from taxai.auth.models import Invitation
from taxai.config import get_settings
from taxai.db import tenant_session
from taxai.models import AuditEvent
from test_integrations_kit import fake_server, integ_env, setup_firm  # noqa: F401
from test_integrations_zoho import FakeZoho, _callback, _connect  # noqa: F401


def test_invitation_returns_real_id_and_audits_it(app):
    admin = new_firm(app)
    r = admin.post("/v1/auth/invitations", json={"email": f"rev-{uuid.uuid4().hex[:6]}@example.com", "role": "reviewer"})
    assert r.status_code == 200, r.text
    inv_id = r.json()["invitation_id"]
    assert inv_id != "None"
    uuid.UUID(inv_id)  # a real id, not the string "None"
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        assert db.get(Invitation, uuid.UUID(inv_id)) is not None
        ev = db.scalars(select(AuditEvent).where(AuditEvent.action == "member.invited")
                        .order_by(AuditEvent.id.desc())).first()
        assert ev.entity_id == inv_id


def test_zoho_callback_redirects_to_the_web_settings_page(app, monkeypatch, fake_server):  # noqa: F811
    """The web app serves settings under /app/settings; /settings/integrations is a 404 there."""
    integ_env(monkeypatch, zoho_client_id="cid", zoho_client_secret="csecret",
              zoho_redirect_uri="https://api.example.in/v1/integrations/zoho/callback")
    FakeZoho(fake_server)
    admin, _, _ = setup_firm(app)
    web = get_settings().web_origin.rstrip("/")
    r = admin.http.get("/v1/integrations/zoho/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"{web}/app/settings/integrations?zoho=denied"
    _, q = _connect(admin)
    r = _callback(admin, q["state"][0])
    assert r.status_code == 303 and r.headers["location"] == f"{web}/app/settings/integrations?zoho=connected"
