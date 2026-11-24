"""FY2024-25 (Income-tax Act 1961) engagements get their own draft rule pack instead of a 422."""
import uuid

from helpers import new_engagement, new_firm
from taxai.db import tenant_session
from taxai.models import Engagement
from taxai.recon import rulepacks


def test_fy2024_25_engagement_selects_its_pack(app):
    a = new_firm(app)
    eid = new_engagement(a, fy="2024-25")["engagement"]["id"]
    codes = {p["code"] for p in a.get("/v1/rule-packs").json()}
    assert "IN-ITA1961-FY2024-25" in codes
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        rp = rulepacks.for_engagement(db, db.get(Engagement, uuid.UUID(eid)))
        assert rp.code == "IN-ITA1961-FY2024-25" and rp.status == "draft"
        rulepacks.validate(rp.content)
    r = a.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": "bank_vs_books"})
    assert r.status_code != 422, r.text
