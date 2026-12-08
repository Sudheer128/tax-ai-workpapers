"""A workpaper whose schedules would all be empty is refused with the documents it needs (seen with a GST template
generated on an income-tax engagement); the engagement's template list says which templates suit it and are ready."""
from helpers import new_engagement, new_firm
from taxai.synthetic import generate


def test_empty_workpaper_refused_and_templates_ranked_by_readiness(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]  # income tax engagement
    files = [f for f in generate("demo") if f.filename.endswith(".csv")]  # books ledger only
    assert a.post(f"/v1/engagements/{eid}/documents",
                  files=[("files", (f.filename, f.data)) for f in files]).json()["results"][0]["ok"]

    r = a.post(f"/v1/engagements/{eid}/workpapers", json={"template_code": "gst_2b_schedule"})
    assert r.status_code == 409, r.text
    body = r.json()
    assert any("GSTR-2B" in m for m in body["missing"]) and any("purchase register" in m for m in body["missing"])
    assert body["reasons"] and not a.get(f"/v1/engagements/{eid}/workpapers").json()

    tpls = {t["code"]: t for t in a.get(f"/v1/engagements/{eid}/workpaper-templates").json()}
    gst = tpls["gst_2b_schedule"]
    assert gst["applies"] is False and gst["ready"] is False and gst["missing"]
    bank = tpls["bank_tieout"]
    assert bank["applies"] and bank["ready"] and "Bank statement lines" in bank["empty_sections"]
    order = list(tpls)
    assert order.index("bank_tieout") < order.index("gst_2b_schedule")  # suitable + ready first

    # a partly filled template is allowed and records its empty sections
    wp = a.post(f"/v1/engagements/{eid}/workpapers", json={"template_code": "bank_tieout"})
    assert wp.status_code == 201, wp.text
    assert "Bank statement lines" in wp.json()["manifest"]["template"]["empty_sections"]
