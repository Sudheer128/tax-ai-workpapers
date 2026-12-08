"""Reconciliation runs against the database: F-019..F-022, F-028, T-004, rule-pack selection, hooks."""
import uuid

import pytest

from helpers import new_engagement, new_firm
from taxai.db import tenant_session
from taxai.recon import samples


def seed(actor, eng_id, source_kind, rows, **kw):
    with tenant_session(uuid.UUID(actor.firm_id)) as db:
        d, txns = samples.seed_transactions(db, uuid.UUID(actor.firm_id), uuid.UUID(eng_id), source_kind, rows, **kw)
        return str(d.id), [str(t.id) for t in txns]


def run(actor, eng_id, kind):
    r = actor.post(f"/v1/engagements/{eng_id}/reconciliations", json={"kind": kind})
    assert r.status_code == 201, r.text
    return r.json()


def excs(actor, eng_id, **params):
    r = actor.get(f"/v1/engagements/{eng_id}/exceptions", params=params)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def bank_setup(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    bdoc, bank = seed(a, eid, "bank", samples.bank_rows(), doc_type="bank_statement", filename="hdfc-apr-2025.pdf")
    ldoc, ledger = seed(a, eid, "ledger", samples.ledger_rows(), filename="tally-bank-book.xlsx")
    return a, eid, bank, ledger, bdoc, ldoc


def test_F022_bank_vs_books_mismatch_amount_and_row_evidence_visible(bank_setup):
    a, eid, bank, ledger, bdoc, ldoc = bank_setup
    r = run(a, eid, "bank_vs_books")
    assert r["rule_pack"] == "IN-ITA1961-FY2025-26@0.1.0" and r["engine_version"] == "recon-1.1.0"
    assert len(r["input_hash"]) == 64
    s = r["summary"]
    assert s["matched"] == 3 and s["exceptions"] == 5 and s["exceptions_open"] == 5
    assert s["sme_approval_required"] is True and "SME approval required" in s["approval_note"]
    assert s["totals"]["left_paise"] == sum(x["amount_paise"] for x in samples.bank_rows())

    mm = excs(a, eid, kind="amount_mismatch")
    assert len(mm) == 1
    e = mm[0]
    assert e["amount_paise"] == 8_100_000 and e["details"]["diff_paise"] == 8_100_000
    assert e["recon_kind"] == "bank_vs_books" and "₹81,000.00" in e["explanation"]
    for side, doc, name, tid in (("left_txn", bdoc, "hdfc-apr-2025.pdf", bank[2]),
                                 ("right_txn", ldoc, "tally-bank-book.xlsx", ledger[2])):
        t = e[side]
        assert t["id"] == tid and t["document_id"] == doc and t["document_name"] == name
        assert t["page_no"] == 1 and len(t["bbox"]) == 4 and t["evidence"]["document_id"] == doc
        assert t["parser_version"] == "synthetic-1" and t["row_index"] == 2

    matches = a.get(f"/v1/reconciliations/{r['id']}/matches").json()
    assert len(matches) == 3 and all(m["explanation"] and m["left_txn"]["evidence"]["bbox"] for m in matches)
    assert {m["match_type"] for m in matches} == {"exact", "tolerance"}
    runs = a.get(f"/v1/engagements/{eid}/reconciliations").json()
    assert [x["id"] for x in runs] == [r["id"]]
    assert a.get(f"/v1/reconciliations/{r['id']}").json()["summary"] == s


def test_T004_rerun_identical_totals_and_exception_ids(bank_setup):
    a, eid, *_ = bank_setup
    r1 = run(a, eid, "bank_vs_books")
    e1 = excs(a, eid)
    r2 = run(a, eid, "bank_vs_books")
    e2 = excs(a, eid)
    assert r1["id"] != r2["id"]
    assert r1["input_hash"] == r2["input_hash"] and r1["summary"] == r2["summary"]
    assert sorted((x["id"], x["stable_key"]) for x in e1) == sorted((x["id"], x["stable_key"]) for x in e2)
    assert all(x["run_id"] == r2["id"] for x in e2)

    # A resolution survives the rerun because its stable_key persists.
    target = next(x for x in e2 if x["kind"] == "missing_in_books")
    assert a.post(f"/v1/exceptions/{target['id']}/resolve",
                  json={"disposition": "books_adjusted", "reason": "Bank charges JV passed on 30-04"}).status_code == 200
    r3 = run(a, eid, "bank_vs_books")
    after = {x["id"]: x for x in excs(a, eid)}
    assert after[target["id"]]["status"] == "resolved" and after[target["id"]]["disposition"] == "books_adjusted"
    assert r3["summary"]["exceptions_resolved"] == 1 and r3["summary"]["exceptions_open"] == 4
    assert r3["input_hash"] == r1["input_hash"] and r3["summary"]["totals"] == r1["summary"]["totals"]


def test_T004_reparse_with_new_ids_keeps_keys_and_resolution(bank_setup):
    a, eid, bank, ledger, bdoc, ldoc = bank_setup
    run(a, eid, "bank_vs_books")
    before = {x["stable_key"]: x for x in excs(a, eid)}
    amb = next(x for x in before.values() if x["kind"] == "ambiguous_match")
    a.post(f"/v1/exceptions/{amb['id']}/waive", json={"reason": "Two identical Kapoor receipts; immaterial"})
    # The ledger is re-parsed: old rows superseded, identical new rows with new ids.
    from taxai.models import Transaction
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        for t in db.query(Transaction).filter(Transaction.id.in_([uuid.UUID(x) for x in ledger])):
            t.superseded = True
    seed(a, eid, "ledger", samples.ledger_rows(), filename="tally-bank-book-v2.xlsx")
    run(a, eid, "bank_vs_books")
    after = {x["stable_key"]: x for x in excs(a, eid)}
    assert set(after) == set(before)
    assert after[amb["stable_key"]]["status"] == "waived" and after[amb["stable_key"]]["id"] == amb["id"]
    # the superseded rows are no longer referenced
    assert not ({x["right_txn_id"] for x in after.values()} & set(ledger))


def test_superseded_rows_skipped_and_obsolete_exceptions_restored(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    seed(a, eid, "bank", [{"txn_date": "2025-09-01", "description": "INT CR", "amount_paise": 124_500,
                           "direction": "cr"}])
    seed(a, eid, "ledger", [{"txn_date": "2025-12-15", "description": "Office rent", "amount_paise": 2_000_000,
                             "direction": "cr"}])  # books must exist for the kind to be ready
    run(a, eid, "bank_vs_books")
    (miss,) = excs(a, eid, kind="missing_in_books")
    a.post(f"/v1/exceptions/{miss['id']}/resolve", json={"disposition": "timing_difference",
                                                         "reason": "Interest booked at year end"})
    _, (lid,) = seed(a, eid, "ledger", [{"txn_date": "2025-09-01", "description": "Interest", "amount_paise": 124_500,
                                         "direction": "dr"}])
    r = run(a, eid, "bank_vs_books")
    assert r["summary"]["matched"] == 1 and excs(a, eid, kind="missing_in_books") == []
    obsolete = excs(a, eid, status="obsolete")
    assert [x["id"] for x in obsolete] == [miss["id"]]
    from taxai.models import Transaction
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        db.get(Transaction, uuid.UUID(lid)).superseded = True
    r = run(a, eid, "bank_vs_books")
    assert r["summary"]["matched"] == 0
    (back,) = excs(a, eid, kind="missing_in_books")
    assert back["id"] == miss["id"] and back["status"] == "resolved"  # prior status restored


def test_recon_completed_hook_fired(bank_setup):
    from taxai import hooks
    seen = []

    def listener(db, run_):
        seen.append((run_.kind, run_.summary["matched"]))
    hooks.fire("noop")  # import listeners first so ours is appended last
    hooks._listeners["recon_completed"].append(listener)
    try:
        a, eid, *_ = bank_setup
        run(a, eid, "bank_vs_books")
    finally:
        hooks._listeners["recon_completed"].remove(listener)
    assert seen == [("bank_vs_books", 3)]


def test_recon_audited(bank_setup):
    a, eid, *_ = bank_setup
    r = run(a, eid, "bank_vs_books")
    ev = [x for x in a.get("/v1/audit", params={"entity_type": "recon_run"}).json() if x["entity_id"] == r["id"]]
    assert ev and ev[0]["after"]["input_hash"] == r["input_hash"] and ev[0]["actor_id"] == a.user_id


def test_F020_ais_vs_books_totals_by_information_code(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    seed(a, eid, "ais", [
        {"txn_date": "2025-09-30", "description": "Interest from savings - SBI", "amount_paise": 1_245_00,
         "section": "SFT-016", "tax_id": "SBIN00001A", "direction": "cr"},
        {"txn_date": "2025-12-31", "description": "Dividend - Infosys", "amount_paise": 8_400_00,
         "section": "SFT-015", "direction": "cr"},
        {"txn_date": "2026-03-31", "description": "Interest on FD - HDFC", "amount_paise": 52_000_00,
         "section": "TDS-194A", "tax_id": "MUMH03189E", "direction": "cr"}], doc_type="ais")
    seed(a, eid, "ledger", [
        {"txn_date": "2025-09-30", "description": "SB interest", "amount_paise": 1_245_00, "direction": "cr"},
        {"txn_date": "2026-03-31", "description": "FD interest HDFC", "amount_paise": 50_000_00,
         "section": "TDS-194A", "tax_id": "MUMH03189E", "direction": "cr"}])
    r = run(a, eid, "ais_vs_books")
    s = r["summary"]
    assert s["matched"] == 1
    assert s["exceptions_by_kind"] == {"amount_mismatch": {"count": 1, "amount_paise": 2_000_00},
                                       "missing_in_books": {"count": 1, "amount_paise": 8_400_00}}
    groups = {g["group"]["section"]: g for g in s["legs"]["ais_vs_books"]["group_totals"]}
    assert groups["TDS194A"]["left_paise"] == 52_000_00 and groups["TDS194A"]["diff_paise"] == 2_000_00
    assert s["totals"]["left_paise"] == 61_645_00


def test_F021_26as_vs_books_and_form16(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    seed(a, eid, "26as", samples.tds_26as_rows() + [
        {"txn_date": "2025-06-30", "description": "Employer salary TDS", "tax_id": "PNEA22222E", "section": "192",
         "amount_paise": 3_00_000_00, "tax_paise": 30_000_00, "direction": "cr"}], doc_type="form26as")
    seed(a, eid, "ledger", samples.tds_books_rows())
    seed(a, eid, "form16", [
        {"txn_date": "2025-06-30", "description": "Q1 Part A", "tax_id": "PNEA22222E", "section": "192",
         "amount_paise": 3_00_000_00, "tax_paise": 25_000_00, "direction": "cr", "extra": {"period": "2025-26-Q1"}}],
        doc_type="form16")
    r = run(a, eid, "26as_vs_books")
    by = r["summary"]["exceptions_by_kind"]
    assert r["summary"]["matched"] == 1
    # the salary 192 row is in 26AS but not in books
    assert by["tds_mismatch"]["count"] == 1 and by["missing_in_books"]["count"] == 2
    assert by["missing_in_26as"]["count"] == 1
    tds = excs(a, eid, kind="tds_mismatch")[0]
    assert tds["details"]["tax_diff_paise"] == -200_000 and tds["left_txn"]["tax_id"] == samples.TAN_B

    f = run(a, eid, "form16_vs_26as")
    (e,) = excs(a, eid, recon_kind="form16_vs_26as")
    assert f["summary"]["matched"] == 0 and e["kind"] == "tds_mismatch"
    assert e["details"]["tax_diff_paise"] == 5_00_000 and e["details"]["left_period"] == "2025-26-Q1"
    # only section 192 rows of 26AS take part in the Form 16 comparison
    assert f["summary"]["legs"]["form16_vs_26as"]["left"]["count"] == 1


def test_F028_gstr2b_vs_books_three_way(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    seed(a, eid, "gstr2b", samples.gstr2b_rows(), doc_type="gstr2b")
    _, purchases = seed(a, eid, "purchase", samples.purchase_rows(), doc_type="purchase_register")
    r = run(a, eid, "gstr2b_vs_books")
    assert list(r["summary"]["legs"]) == ["gstr2b_vs_purchase"]  # no invoices uploaded -> optional leg skipped
    assert r["summary"]["exceptions_by_kind"].keys() == {"partial_match", "period_mismatch", "missing_in_books",
                                                         "missing_in_2b"}
    pm = excs(a, eid, kind="period_mismatch")[0]
    assert pm["details"]["left_period"] == "2025-06" and pm["details"]["right_period"] == "2025-05"
    m2b = excs(a, eid, kind="missing_in_2b")[0]
    assert m2b["right_txn"]["reference"] == "PH-9" and m2b["left_txn"] is None
    # invoices uploaded -> invoice vs purchase register leg runs too
    seed(a, eid, "invoice", [
        {"txn_date": "2025-05-04", "description": "Sharma Steel tax invoice", "tax_id": samples.GSTIN_A,
         "reference": "SS/0101", "amount_paise": 10_000_000, "tax_paise": 1_800_000},
        {"txn_date": "2025-06-02", "description": "Unbooked invoice", "tax_id": samples.GSTIN_B,
         "reference": "GP-90", "amount_paise": 400_000, "tax_paise": 72_000}], doc_type="invoice")
    r = run(a, eid, "gstr2b_vs_books")
    assert set(r["summary"]["legs"]) == {"gstr2b_vs_purchase", "invoice_vs_purchase"}
    inv = r["summary"]["legs"]["invoice_vs_purchase"]
    assert inv["matched"] == 1 and inv["exceptions_by_kind"]["invoice_not_in_books"]["count"] == 1
    assert inv["exceptions_by_kind"]["invoice_not_uploaded"]["count"] == 4


def test_rule_pack_selected_by_tax_law_and_year(app):
    a = new_firm(app)
    e26 = new_engagement(a, fy="2026-27")["engagement"]
    assert e26["tax_law"] == "ITA2025"
    seed(a, e26["id"], "bank", [{"txn_date": "2026-04-10", "amount_paise": 10_000, "direction": "cr"}])
    seed(a, e26["id"], "ledger", [{"txn_date": "2026-04-10", "amount_paise": 10_000, "direction": "dr"}])
    r = run(a, e26["id"], "bank_vs_books")
    assert r["rule_pack"].startswith("IN-ITA2025-TY2026-27@")
    old = new_engagement(a, fy="2023-24", client_name="Old Year")["engagement"]
    resp = a.post(f"/v1/engagements/{old['id']}/reconciliations", json={"kind": "bank_vs_books"})
    assert resp.status_code == 422 and "no rule pack" in resp.json()["detail"]
    bad = a.post(f"/v1/engagements/{e26['id']}/reconciliations", json={"kind": "nonsense"})
    assert bad.status_code == 422


def test_rule_packs_api(app):
    a = new_firm(app)
    packs = {p["code"]: p for p in a.get("/v1/rule-packs").json()}
    p = packs["IN-ITA1961-FY2025-26"]
    assert p["status"] == "draft" and p["sme_approval_required"] and p["tax_law"] == "ITA1961"
    assert set(p["kinds"]) == {"bank_vs_books", "ais_vs_books", "26as_vs_books", "form16_vs_26as", "gstr2b_vs_books",
                               "form16_vs_salary_slips", "ais_vs_26as", "tis_vs_ais", "ais_interest_vs_bank",
                               "capital_gains_vs_ais", "rent_vs_hra"}
    full = a.get("/v1/rule-packs/IN-ITA2025-TY2026-27").json()
    assert full["content"]["kinds"]["26as_vs_books"]["legs"][0]["section_aliases"]["194J"] == "393"
    assert a.get("/v1/rule-packs/NOPE").status_code == 404
    # loading is idempotent (no duplicate rows)
    assert len(a.get("/v1/rule-packs").json()) == len(packs)
