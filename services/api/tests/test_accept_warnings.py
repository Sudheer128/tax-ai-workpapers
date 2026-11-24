"""Reviewer acceptance of review-class parser warnings (closes the 'stuck in review' gap)."""
import uuid

from helpers import invite, make_pdf, new_engagement, new_firm
from taxai.db import tenant_session
from taxai.models import Document, ExtractedField


def _doc_with_warning(admin):
    eid = new_engagement(admin)["engagement"]["id"]
    r = admin.post(f"/v1/engagements/{eid}/documents",
                   files=[("files", ("stmt.pdf", make_pdf(["Synthetic statement"]), "application/pdf"))]).json()
    did = r["results"][0]["document"]["id"]
    fid = uuid.UUID(admin.firm_id)
    with tenant_session(fid) as db:
        d = db.get(Document, uuid.UUID(did))
        d.status = "needs_review"
        d.quality_flags = ["parse:totals_mismatch: closing balance differs from rows by 900.00"]
        db.add(ExtractedField(firm_id=fid, document_id=d.id, field_key="closing_balance", data_type="money",
                              value_paise=100, confidence=0.5, critical=True, extractor="t", parser_version="t",
                              status="needs_review"))
    return did


def test_accept_warnings_requires_reviewer_reason_and_answered_fields(app):
    admin = new_firm(app)
    did = _doc_with_warning(admin)
    preparer = invite(app, admin, "preparer")
    reviewer = invite(app, admin, "reviewer")
    assert preparer.post(f"/v1/documents/{did}/accept-warnings", json={"reason": "checked with bank"}).status_code == 403
    assert reviewer.post(f"/v1/documents/{did}/accept-warnings", json={"reason": "ok"}).status_code == 422
    r = reviewer.post(f"/v1/documents/{did}/accept-warnings", json={"reason": "checked with bank copy"})
    assert r.status_code == 409 and "field" in r.json()["detail"]  # pending critical field first

    field = next(f for f in reviewer.get(f"/v1/documents/{did}/fields").json() if f["status"] == "needs_review")
    assert reviewer.patch(f"/v1/fields/{field['id']}", json={"action": "confirm", "reason": "matches page"}).status_code == 200
    assert reviewer.get(f"/v1/documents/{did}").json()["status"] == "needs_review"  # warning still blocks

    r = reviewer.post(f"/v1/documents/{did}/accept-warnings", json={"reason": "checked with bank copy"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["quality_flags"] and all(f.startswith("accepted:parse:") for f in body["quality_flags"])
    ev = next(a for a in admin.get("/v1/audit").json() if a["action"] == "document.warnings_accepted")
    assert ev["actor_id"] == reviewer.user_id and ev["meta"]["reason"] == "checked with bank copy"
    assert ev["before"]["warnings"]
    assert reviewer.post(f"/v1/documents/{did}/accept-warnings", json={"reason": "again please"}).status_code == 409
