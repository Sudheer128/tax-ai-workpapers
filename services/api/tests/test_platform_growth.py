"""PLATFORM growth: F-056 firm branding / custom domain, F-065 referral & partner attribution."""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from helpers import invite, new_engagement, new_firm
from test_platform_support import csv, tsession, upload


@pytest.fixture
def dns(monkeypatch):
    """In-memory DNS TXT zone (no network)."""
    from taxai.branding import api as branding
    zone: dict[str, list[str]] = {}
    monkeypatch.setattr(branding, "txt_records", lambda name: zone.get(name, []))
    branding._cache.clear()
    return zone


# ---------------------------------------------------------------- F-056

def test_F056_branding_theme_per_tenant(app):
    a, b = new_firm(app, "Alpha CA"), new_firm(app, "Beta CA")
    e = new_engagement(a)
    r = a.put("/v1/firm/branding", json={"logo_url": "https://cdn.alpha.example/logo.png", "primary_color": "#123456",
                                         "accent_color": "#abcdef", "display_name": "Alpha Chartered Accountants"})
    assert r.status_code == 200 and r.json()["primary_color"] == "#123456"
    assert a.put("/v1/firm/branding", json={"primary_color": "blue"}).status_code == 422
    assert a.put("/v1/firm/branding", json={"logo_url": "http://insecure.example/logo.png"}).status_code == 422
    assert invite(app, a, "preparer").put("/v1/firm/branding", json={"primary_color": "#000000"}).status_code == 403
    # the client portal user sees their firm's theme; another firm never does
    cl = invite(app, a, "client", client_id=e["client"]["id"])
    assert cl.get("/v1/firm/branding").json()["display_name"] == "Alpha Chartered Accountants"
    assert cl.get("/v1/auth/me").json()["firm"]["theme"]["primary_color"] == "#123456"
    bb = b.get("/v1/firm/branding").json()
    assert bb["display_name"] == "Beta CA" and bb["primary_color"] is None and bb["logo_url"] is None


def test_F056_custom_domain_txt_verification_without_crossover(app, dns):
    a, b = new_firm(app, "Alpha CA"), new_firm(app, "Beta CA")
    a.put("/v1/firm/branding", json={"primary_color": "#112233", "display_name": "Alpha"})
    assert a.put("/v1/firm/branding", json={"custom_domain": "not a domain"}).status_code == 422
    assert a.put("/v1/firm/branding", json={"custom_domain": "x.localhost"}).status_code == 422
    out = a.put("/v1/firm/branding", json={"custom_domain": "Portal.Alpha-CA.in"}).json()
    assert out["custom_domain"] == "portal.alpha-ca.in" and out["domain_verified"] is False
    v = out["verification"]
    assert v["type"] == "TXT" and v["name"] == "_taxai-verify.portal.alpha-ca.in"
    anon = TestClient(app)
    assert anon.get("/v1/public/branding", params={"domain": "portal.alpha-ca.in"}).status_code == 404
    assert a.post("/v1/firm/branding/domain/verify").json()["verified"] is False  # TXT not published yet
    dns[v["name"]] = ["some-other-record", v["value"]]
    assert a.post("/v1/firm/branding/domain/verify").json()["verified"] is True
    theme = anon.get("/v1/public/branding", params={"domain": "portal.alpha-ca.in:443"}).json()
    assert theme == {"display_name": "Alpha", "logo_url": None, "primary_color": "#112233", "accent_color": None}
    # firm B claims the same domain: its token differs, so it can never verify against A's DNS record
    bo = b.put("/v1/firm/branding", json={"custom_domain": "portal.alpha-ca.in"}).json()
    assert bo["verification"]["value"] != v["value"]
    assert b.post("/v1/firm/branding/domain/verify").json()["verified"] is False
    assert anon.get("/v1/public/branding", params={"domain": "portal.alpha-ca.in"}).json()["display_name"] == "Alpha"
    # forged TXT pointing at B with a bad signature resolves nothing
    dns["_taxai-verify.evil.example.in"] = [f"taxai-verify={uuid.UUID(b.firm_id).hex}.{'0' * 32}"]
    assert anon.get("/v1/public/branding", params={"domain": "evil.example.in"}).status_code == 404
    # changing the domain resets verification
    assert a.put("/v1/firm/branding", json={"custom_domain": "docs.alpha-ca.in"}).json()["domain_verified"] is False


# ---------------------------------------------------------------- F-065

def test_F065_referral_codes_invites_and_attribution(app):
    ref = new_firm(app, "Referrer & Co")
    assert invite(app, ref, "preparer").post("/v1/referrals", json={}).status_code == 403
    code = ref.post("/v1/referrals", json={"kind": "partner", "label": "CA society webinar"}).json()
    assert code["invite_url"].endswith(f"/r/{code['code']}") and code["clicks"] == 0
    anon = TestClient(app)
    o = anon.get(f"/v1/referrals/{code['code']}", params={"anon_id": "visitor-abcdef12"}).json()
    assert o["valid"] and o["referred_by"] == "Referrer & Co" and "/demo" in o["cta"]["demo_url"]
    assert anon.get("/v1/referrals/not-a-code").status_code == 404
    tampered = code["code"][:-1] + ("a" if code["code"][-1] != "a" else "b")
    assert anon.get(f"/v1/referrals/{tampered}").status_code == 404
    before = ref.get("/v1/billing/plan").json()["extra_credits"]
    newbie = new_firm(app, "New Firm")
    assert newbie.post(f"/v1/referrals/{code['code']}/redeem").json()["ok"] is True
    assert newbie.post(f"/v1/referrals/{code['code']}/redeem").status_code == 409  # once per firm
    assert ref.post(f"/v1/referrals/{code['code']}/redeem").status_code == 409  # no self-referral
    listed = ref.get("/v1/referrals").json()[0]
    assert listed["clicks"] == 1 and listed["signups"] == 1 and listed["reward_credits"] == 200
    assert ref.get("/v1/billing/plan").json()["extra_credits"] == before + 200
    # the referrer never learns who signed up
    assert newbie.firm_id not in str(ref.get("/v1/referrals").json()) and "New Firm" not in str(ref.get("/v1/referrals").json())
    # demo workspaces can neither create nor redeem codes
    demo = TestClient(app).post("/v1/demo/start").json()
    h = {"Authorization": f"Bearer {demo['token']}"}
    assert TestClient(app).post(f"/v1/referrals/{code['code']}/redeem", headers=h).status_code == 403
    assert TestClient(app).post("/v1/referrals", json={}, headers=h).status_code == 403


def test_F065_rewards_never_based_on_client_data(app):
    from taxai.referrals.models import ReferralAttribution
    from taxai.referrals.service import reward_for
    ref = new_firm(app, "Ref Two")
    c1 = ref.post("/v1/referrals", json={}).json()["code"]
    small, big = new_firm(app, "Small Firm"), new_firm(app, "Big Firm")
    for i in range(3):  # the big firm has lots of clients and documents
        e = new_engagement(big, client_name=f"Client {i}")
        upload(big, e["engagement"]["id"], [(f"doc{i}.csv", csv(str(i)))])
    small.post(f"/v1/referrals/{c1}/redeem")
    big.post(f"/v1/referrals/{c1}/redeem")
    with tsession(ref.firm_id) as db:
        grants = [r for (r,) in db.execute(text("select credits from credit_grants where source='referral'"))]
        cols = {r[0] for r in db.execute(text(
            "select column_name from information_schema.columns where table_name = 'referral_attributions'"))}
    assert grants == [200, 200]  # same reward regardless of the referred firm's volume
    assert cols == {"id", "firm_id", "code_id", "event", "referred_firm_id", "anon_id", "at"}  # no client data stored
    # the reward rule is a pure function of the attribution event
    att = ReferralAttribution(event="signup", referred_firm_id=uuid.uuid4())
    assert reward_for(att) == 200
    assert reward_for(ReferralAttribution(event="click")) == 0
    # the referred firm's data stays invisible to the referrer
    assert ref.get("/v1/clients").json() == []
