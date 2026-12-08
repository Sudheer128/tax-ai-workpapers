"""PLATFORM retention: F-050 deletion policy job and right-to-delete."""
import uuid

from sqlalchemy import text

from helpers import invite, new_engagement, new_firm
from test_platform_support import classify_by_filename, csv, tsession, upload


def _derived(firm_id, doc_id, eid):
    """Add a page, a field, a transaction and a reconciliation that used it (as other modules would)."""
    with tsession(firm_id) as db:
        db.execute(text("insert into pages (id, firm_id, document_id, page_no, width, height, text, words, ocr) "
                        "values (gen_random_uuid(), :f, :d, 1, 595, 842, 'x', '[]', false)"), {"f": firm_id, "d": doc_id})
        db.execute(text("insert into extracted_fields (id, firm_id, document_id, field_key, data_type, value_paise, confidence, critical, extractor, parser_version, status) "
                        "values (gen_random_uuid(), :f, :d, 'total', 'money', 100, 1, true, 't', 'p', 'auto')"), {"f": firm_id, "d": doc_id})
        txn = db.execute(text("insert into transactions (id, firm_id, engagement_id, document_id, source_kind, row_index, amount_paise, direction, description, extra, parser_version, superseded) "
                              "values (gen_random_uuid(), :f, :e, :d, 'bank', 1, 100, 'cr', 'x', '{}', 'p', false) returning id"),
                         {"f": firm_id, "e": eid, "d": doc_id}).scalar()
        run = db.execute(text("insert into recon_runs (id, firm_id, engagement_id, kind, rule_pack, engine_version, input_hash, params, summary, status, created_at) "
                              "values (gen_random_uuid(), :f, :e, 'bank_vs_books', 'rp', '1', 'h', '{}', '{}', 'done', now()) returning id"),
                         {"f": firm_id, "e": eid}).scalar()
        db.execute(text("insert into exceptions (id, firm_id, run_id, engagement_id, stable_key, kind, severity, amount_paise, left_txn_id, candidates, status, created_at) "
                        "values (gen_random_uuid(), :f, :r, :e, 'k', 'missing_in_books', 'low', 100, :t, '[]', 'open', now())"),
                   {"f": firm_id, "r": run, "e": eid, "t": txn})
        db.execute(text("insert into workpapers (id, firm_id, engagement_id, template_code, template_version, version, status, manifest, created_at) "
                        "values (gen_random_uuid(), :f, :e, 't', '1', 1, 'draft', :m, now())"),
                   {"f": firm_id, "e": eid, "m": f'{{"documents": ["{doc_id}"]}}'})


def _count(firm_id, table):
    with tsession(firm_id) as db:
        return db.execute(text(f"select count(*) from {table}")).scalar()


def test_F050_retention_job_deletes_old_documents_derived_rows_and_blobs(app, monkeypatch):
    classify_by_filename(monkeypatch)
    from taxai.storage import store
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    old, new = upload(a, eid, [("form16_old.csv", csv("old")), ("ais_new.csv", csv("new"))]).json()["results"]
    old_id, new_id = old["document"]["id"], new["document"]["id"]
    _derived(a.firm_id, old_id, eid)
    with tsession(a.firm_id) as db:
        db.execute(text("update documents set created_at = now() - interval '400 days' where id = :d"), {"d": old_id})
        old_key = db.execute(text("select storage_key from documents where id = :d"), {"d": old_id}).scalar()
    a.post(f"/v1/comments", json={"ref_type": "document", "ref_id": old_id, "body": "note"})
    assert a.get(f"/v1/engagements/{eid}/checklist").status_code == 200
    a.patch("/v1/firm/settings", json={"retention_days": 365})
    assert a.get("/v1/retention/policy").json()["retention_days"] == 365
    from taxai.jobs import enqueue
    with tsession(a.firm_id) as db:
        enqueue(db, uuid.UUID(a.firm_id), "retention_sweep", f"{a.firm_id}:test", {})
    with tsession(a.firm_id) as db:
        assert db.execute(text("select status from job_runs where idempotency_key = :k"),
                          {"k": f"retention_sweep:{a.firm_id}:test"}).scalar() == "done"
    ids = {d["id"] for d in a.get(f"/v1/engagements/{eid}/documents").json()}
    assert ids == {new_id}
    for t in ("pages", "extracted_fields", "transactions", "recon_runs", "exceptions", "workpapers", "comments"):
        assert _count(a.firm_id, t) == 0, t
    try:
        store().get(old_key)
        raise AssertionError("blob still present")
    except FileNotFoundError:
        pass
    items = {i["code"]: i for i in a.get(f"/v1/engagements/{eid}/checklist").json()}
    assert items["form16"]["status"] == "missing" and items["ais"]["status"] == "received"
    events = a.get("/v1/audit", params={"entity_type": "document", "entity_id": old_id}).json()
    deleted = next(e for e in events if e["action"] == "retention.document_deleted")
    assert "form16_old" not in str(deleted)  # ids and hashes only, no file names
    assert any(e["action"] == "retention.purged" for e in a.get("/v1/audit").json())
    # idempotent: a second sweep deletes nothing more
    assert a.post("/v1/retention/run").json()["documents"] == 0
    assert a.post("/v1/retention/run").status_code == 200


def test_F050_retention_is_tenant_isolated_and_admin_only(app):
    a, b = new_firm(app, "Firm A"), new_firm(app, "Firm B")
    ea, eb = new_engagement(a)["engagement"]["id"], new_engagement(b)["engagement"]["id"]
    upload(a, ea, [("x.csv", csv("a"))])
    upload(b, eb, [("y.csv", csv("b"))])
    with tsession(b.firm_id) as db:
        db.execute(text("update documents set created_at = now() - interval '4000 days'"))
    assert invite(app, a, "preparer").post("/v1/retention/run").status_code == 403
    assert a.post("/v1/retention/run").json()["documents"] == 0  # A's sweep never touches B
    assert len(b.get(f"/v1/engagements/{eb}/documents").json()) == 1
    assert b.post("/v1/retention/run").json()["documents"] == 1


def test_F050_right_to_delete_client_data(app):
    a = new_firm(app)
    gone, kept = new_engagement(a, client_name="Erase Me"), new_engagement(a, client_name="Keep Me")
    eid = gone["engagement"]["id"]
    d = upload(a, eid, [("x.csv", csv("gone"))]).json()["results"][0]["document"]["id"]
    upload(a, kept["engagement"]["id"], [("y.csv", csv("kept"))])
    _derived(a.firm_id, d, eid)
    a.post(f"/v1/engagements/{eid}/tasks", json={"title": "follow up"})
    a.post("/v1/share-links", json={"engagement_id": eid})
    cl = invite(app, a, "client", client_id=gone["client"]["id"])
    url = f"/v1/privacy/clients/{gone['client']['id']}/erase"
    assert invite(app, a, "reviewer").post(url, json={"confirm_client_name": "Erase Me", "reason": "DPDP request"}).status_code == 403
    assert a.post(url, json={"confirm_client_name": "erase me", "reason": "DPDP request"}).status_code == 422
    r = a.post(url, json={"confirm_client_name": "Erase Me", "reason": "DPDP request"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["documents"] == 1 and out["engagements"] == 1 and out["client_accounts_removed"] == 1
    assert {c["name"] for c in a.get("/v1/clients").json()} == {"Keep Me"}
    assert a.get(f"/v1/engagements/{eid}").status_code == 404
    assert len(a.get(f"/v1/engagements/{kept['engagement']['id']}/documents").json()) == 1
    for t in ("tasks", "share_links", "checklist_items", "transactions", "workpapers"):
        with tsession(a.firm_id) as db:
            n = db.execute(text(f"select count(*) from {t} where " +
                                ("scope->>'engagement_id' = :e" if t == "share_links" else "engagement_id = :e")), {"e": eid}).scalar()
        assert n == 0, t
    assert cl.get("/v1/engagements").status_code == 403  # client portal account removed
    assert any(e["action"] == "privacy.client_erased" for e in a.get("/v1/audit").json())


def test_F050_stale_resumable_uploads_lose_their_chunks(app):
    from datetime import datetime, timedelta, timezone
    from pathlib import Path

    from taxai.config import get_settings
    from taxai.retention.service import abort_stale_uploads
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    up = a.post(f"/v1/engagements/{eid}/uploads", json={"filename": "half.csv", "size_bytes": 100}).json()
    a.put(f"/v1/uploads/{up['id']}/chunk", params={"offset": 0}, content=b"date,description,amount\n")
    chunks = lambda: [p for p in Path(get_settings().storage_dir).rglob("*") if up["id"] in p.as_posix() and p.is_file()]  # noqa: E731
    assert len(chunks()) == 1
    with tsession(a.firm_id) as db:
        assert abort_stale_uploads(db) == 0  # still fresh
        assert abort_stale_uploads(db, datetime.now(timezone.utc) + timedelta(days=8)) == 1
    assert not chunks() and a.get(f"/v1/uploads/{up['id']}").json()["status"] == "aborted"
