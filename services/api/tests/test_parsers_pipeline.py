"""DOCAI-A pipeline stages 60 (parse) and 65 (normalize) end to end through the upload API."""
import json
import uuid

from sqlalchemy import select

from helpers import new_engagement, new_firm
from taxai.db import tenant_session
from taxai.models import Document, ExtractedField, Page, Transaction, UsageEvent
from taxai.parsers.base import PARSER_VERSION
from taxai.synthetic import generate

_packs: dict = {}


def pack(name):
    if name not in _packs:
        _packs[name] = generate(name)
    return _packs[name]


def upload(actor, eid, files) -> list[dict]:
    r = actor.post(f"/v1/engagements/{eid}/documents",
                   files=[("files", (f.filename, f.data, f.mime)) for f in files])
    assert r.status_code == 200, r.text
    out = r.json()["results"]
    assert all(x["ok"] for x in out), out
    return [x["document"] for x in out]


def rows(firm_id, model, **where):
    with tenant_session(uuid.UUID(firm_id)) as db:
        q = select(model)
        for k, v in where.items():
            q = q.where(getattr(model, k) == (uuid.UUID(v) if isinstance(v, str) and k.endswith("id") else v))
        out = db.scalars(q).all()
        db.expunge_all()
        return out


def doc(actor, did):
    return actor.get(f"/v1/documents/{did}").json()


def _bank_a(name="bank_vs_books"):
    return next(f for f in pack(name) if f.doc_type == "bank_statement" and f.truth.get("layout") == "A"
                and "duplicate_of" not in f.truth and "version_of" not in f.truth)


def test_upload_produces_transactions_with_provenance(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    bank = _bank_a("demo")
    ledger = next(f for f in pack("demo") if f.doc_type == "ledger")
    d_bank, d_led = upload(a, eid, [bank, ledger])
    b = doc(a, d_bank["id"])
    assert b["status"] == "ready", b
    assert b["doc_type"] == "bank_statement" and b["page_count"] >= 3
    txns = sorted(rows(a.firm_id, Transaction, document_id=d_bank["id"]), key=lambda t: t.row_index)
    truth = bank.truth["transactions"]
    assert len(txns) == len(truth)
    for t, w in zip(txns, truth):
        assert (t.txn_date.isoformat(), t.amount_paise, t.direction, t.balance_paise) == \
               (w["txn_date"], w["amount_paise"], w["direction"], w["balance_paise"])
        assert t.source_kind == "bank" and t.page_no >= 1 and len(t.bbox) == 4 and t.extra["snippet"]
        assert t.parser_version == PARSER_VERSION and t.engagement_id == uuid.UUID(eid) and not t.superseded
    salary = [t for t in txns if t.counterparty and t.reference and t.extra.get("reference_from_narration") is None]
    assert salary, "references from the Chq./Ref. column"
    assert any(t.counterparty for t in txns)  # stage 65 derived counterparties from narrations
    fields = {f.field_key: f for f in rows(a.firm_id, ExtractedField, document_id=d_bank["id"])}
    for k in ("opening_balance", "closing_balance"):
        f = fields[k]
        assert f.value_paise == bank.truth["fields"][k] and f.critical and f.page_no and f.bbox and f.snippet
        assert f.status == "auto" and f.parser_version == PARSER_VERSION and f.extractor == "parser"
    assert fields["account_masked"].value_text == bank.truth["fields"]["account_masked"]
    pages = rows(a.firm_id, Page, document_id=d_bank["id"])
    assert len(pages) == b["page_count"] and pages[0].words
    # pages are metered once by billing (document_processed hook): quantity = page count, never per stage
    usage = [u for u in rows(a.firm_id, UsageEvent, kind="page_processed") if u.ref["document_id"] == d_bank["id"]]
    assert sum(u.quantity for u in usage) == b["page_count"]

    led = doc(a, d_led["id"])
    assert led["status"] == "ready" and led["doc_type"] == "ledger"
    lt = rows(a.firm_id, Transaction, document_id=d_led["id"])
    assert len(lt) == len(ledger.truth["transactions"])
    assert all(t.source_kind == "ledger" and t.extra["source_ref"]["cells"]["date"].startswith("row ") for t in lt)
    assert all(t.page_no is None and t.bbox is None for t in lt)


def test_T008_wrong_year_form26as_blocked(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    files = pack("ais_26as")
    wrong = next(f for f in files if f.truth.get("wrong_year"))
    right = next(f for f in files if f.doc_type == "form26as" and f.filename.endswith(".txt") and not f.truth.get("wrong_year"))
    dw, dr = upload(a, eid, [wrong, right])
    w = doc(a, dw["id"])
    assert w["status"] == "rejected" and w["error"].startswith("wrong_year:")
    assert "2024-25" in w["error"] and "2025-26" in w["error"]
    assert rows(a.firm_id, Transaction, document_id=dw["id"]) == []
    r = doc(a, dr["id"])
    assert r["status"] == "ready" and r["doc_type"] == "form26as"
    assert len(rows(a.firm_id, Transaction, document_id=dr["id"])) == len(right.truth["transactions"])
    # the same prior-year statement is accepted by the prior-year engagement (versioned by period)
    eid_prev = new_engagement(a, fy="2024-25", client_name="Prior Year Client")["engagement"]["id"]
    (dp,) = upload(a, eid_prev, [wrong])
    assert doc(a, dp["id"])["status"] == "ready"


def test_idempotent_rerun_no_duplicate_transactions(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    bank = _bank_a()
    (d,) = upload(a, eid, [bank])
    first = rows(a.firm_id, Transaction, document_id=d["id"])
    n_fields = len(rows(a.firm_id, ExtractedField, document_id=d["id"]))
    with tenant_session(uuid.UUID(a.firm_id)) as db:  # a reviewer confirmed one value
        f = db.scalar(select(ExtractedField).where(ExtractedField.document_id == uuid.UUID(d["id"]),
                                                   ExtractedField.field_key == "ifsc"))
        f.status, f.value_text = "corrected", "KSYN0000001"
    for _ in range(2):
        r = a.post(f"/v1/documents/{d['id']}/retry")
        assert r.status_code == 200, r.text
    again = rows(a.firm_id, Transaction, document_id=d["id"])
    assert len(again) == len(first) == len(bank.truth["transactions"])
    assert len({t.row_index for t in again}) == len(again)
    assert sorted((t.row_index, t.amount_paise) for t in again) == sorted((t.row_index, t.amount_paise) for t in first)
    fields = rows(a.firm_id, ExtractedField, document_id=d["id"])
    assert len(fields) == n_fields
    ifsc = [f for f in fields if f.field_key == "ifsc"]
    assert len(ifsc) == 1 and ifsc[0].value_text == "KSYN0000001" and ifsc[0].status == "corrected"
    usage = [u for u in rows(a.firm_id, UsageEvent, kind="page_processed") if u.ref["document_id"] == d["id"]]
    assert sum(u.quantity for u in usage) == doc(a, d["id"])["page_count"]  # retries are not double-metered


def test_F013_revised_version_supersedes_older(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    files = pack("bank_vs_books")
    orig = _bank_a()
    dup = next(f for f in files if f.truth.get("duplicate_of"))
    rev = next(f for f in files if f.truth.get("version_of"))
    (d0,) = upload(a, eid, [orig])
    (d1,) = upload(a, eid, [dup])
    assert d1["status"] == "duplicate"
    assert rows(a.firm_id, Transaction, document_id=d1["id"]) == []  # never posted before resolution
    r = a.post(f"/v1/documents/{d1['id']}/resolve-duplicate", json={"action": "supersede"})
    assert r.status_code == 200, r.text
    old = rows(a.firm_id, Transaction, document_id=d0["id"])
    new = rows(a.firm_id, Transaction, document_id=d1["id"])
    assert old and all(t.superseded for t in old)
    assert new and not any(t.superseded for t in new)
    # a revised statement (different bytes) linked as a new version: the older one stops counting
    (d2,) = upload(a, eid, [rev])
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        db.get(Document, uuid.UUID(d2["id"])).version_of = uuid.UUID(d1["id"])
    a.post(f"/v1/documents/{d2['id']}/retry")
    live = [t for t in rows(a.firm_id, Transaction, engagement_id=eid) if not t.superseded]
    assert {t.document_id for t in live} == {uuid.UUID(d2["id"])}
    assert len(live) == len(rev.truth["transactions"])
    # re-processing the older document keeps it superseded (a newer version exists)
    a.post(f"/v1/documents/{d1['id']}/retry")
    assert all(t.superseded for t in rows(a.firm_id, Transaction, document_id=d1["id"]))


def test_F015_totals_break_routes_to_review(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    tam = next(f for f in pack("tampered") if "balance" in f.filename)
    (d,) = upload(a, eid, [tam])
    out = doc(a, d["id"])
    assert out["status"] == "needs_review"
    assert any(f.startswith("parse:running_balance_break") for f in out["quality_flags"])
    assert any(f.startswith("parse:closing_balance_mismatch") for f in out["quality_flags"])
    closing = next(f for f in rows(a.firm_id, ExtractedField, document_id=d["id"]) if f.field_key == "closing_balance")
    assert closing.critical and closing.confidence < 0.9 and closing.status == "needs_review"
    k = tam.truth["planted"][0]["row_index"]
    t = next(t for t in rows(a.firm_id, Transaction, document_id=d["id"]) if t.row_index == k)
    assert t.extra.get("balance_break") is True


def test_F020_ais_detail_reconciled_against_summary_download(app):
    files = pack("ais_26as")
    detail = next(f for f in files if f.doc_type == "ais" and f.filename.endswith(".json"))
    summary = next(f for f in files if f.doc_type == "ais" and f.filename.endswith(".pdf"))
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    ds, dd = upload(a, eid, [summary, detail])
    assert doc(a, ds["id"])["status"] == "ready" and doc(a, dd["id"])["status"] == "ready"

    # an internally consistent detail file that is missing one entry the summary download reports
    d = json.loads(detail.data)
    g = d["tdsTcsInformation"][0]
    removed = g["details"].pop()
    g["count"] -= 1
    g["amount"] = round(g["amount"] - removed["amountPaidCredited"], 2)
    s = next(x for x in d["summary"] if x["informationCode"] == g["informationCode"])
    s["count"] -= 1
    s["amount"] = round(s["amount"] - removed["amountPaidCredited"], 2)
    b = new_firm(app)
    eid2 = new_engagement(b)["engagement"]["id"]
    (ds2,) = upload(b, eid2, [summary])
    from taxai.synthetic import SyntheticFile
    (dd2,) = upload(b, eid2, [SyntheticFile("AIS_partial.json", json.dumps(d).encode(), "ais", {})])
    out = doc(b, dd2["id"])
    assert out["status"] == "needs_review"
    assert any(f.startswith("parse:summary_mismatch") and g["informationCode"] in f for f in out["quality_flags"])


def test_gstr2b_and_register_through_pipeline(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    files = [f for f in pack("gst") if f.doc_type in ("gstr2b", "purchase_register")]
    docs = upload(a, eid, files)
    for f, d in zip(files, docs):
        out = doc(a, d["id"])
        assert out["status"] == "ready" and out["doc_type"] == f.doc_type, out
        tx = rows(a.firm_id, Transaction, document_id=d["id"])
        assert len(tx) == len(f.truth["transactions"])
        assert all(t.tax_id and t.extra["ref_key"] and t.extra.get("tax_id_kind") == "gstin" for t in tx)
        assert all(t.extra["tax_period"] for t in tx)
