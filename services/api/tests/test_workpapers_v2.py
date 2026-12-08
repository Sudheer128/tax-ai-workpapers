"""WP V2 acceptance tests: F-030 consolidation, F-038 NL workpaper builder, F-063 template marketplace,
plus the bank tie-out built-in."""
import copy
import json
import re
import uuid
from datetime import date


from helpers import invite, new_engagement, new_firm
from test_workpapers import EVIDENCE_RE, Seed, generate, load_xlsx, seeded


# ---------------------------------------------------------------- bank tie-out built-in

def test_bank_tieout_ties_and_flags_difference(app):
    admin = new_firm(app)
    eid = new_engagement(admin)["engagement"]["id"]
    with seeded(admin.firm_id, eid) as db:
        s = Seed(db, admin.firm_id, eid)
        bank = s.doc("HDFC_statement.pdf", "bank_statement", [["HDFC BANK statement"]])
        books = s.doc("Bank_ledger.pdf", "ledger", [["Bank ledger"]])
        b1 = s.txn(bank, "bank", 5000000, "cr", balance_paise=5000000, description="NEFT from client")
        b2 = s.txn(bank, "bank", 1234550, "dr", balance_paise=3765450, description="Rent")
        b3 = s.txn(bank, "bank", 11800, "dr", balance_paise=3753650, description="Bank charges")
        l1 = s.txn(books, "ledger", 5000000, "dr", account_code="HDFC", description="Receipt")
        l2 = s.txn(books, "ledger", 1234550, "cr", account_code="HDFC", description="Rent")
        run = s.run("bank_vs_books", matches=[(b1, l1), (b2, l2)])
        s.exc(run, "missing_in_books", "medium", 11800, left=b3)
    wp = generate(admin, eid, "bank_tieout")
    assert wp.status_code == 201, wp.text
    _, wb = load_xlsx(admin, wp.json()["id"])
    ws = wb["Tie-out"]
    texts = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert any("Does NOT tie: difference -₹118.00" in t for t in texts)
    assert any("missing_in_books" in t for t in texts)
    assert wp.json()["manifest"]["verification"]["ok"]


# ---------------------------------------------------------------- F-030 consolidation

def _entity(admin, client_id, name, parent=None, kind="subsidiary", pan=None):
    r = admin.post(f"/v1/clients/{client_id}/entities", json={"name": name, "kind": kind, "parent_id": parent, "pan": pan})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_F030_consolidation_eliminations_traceable_and_differences_explained(app):
    admin = new_firm(app)
    e = new_engagement(admin, client_name="Alpha Holdings Ltd")
    eid, cid = e["engagement"]["id"], e["client"]["id"]
    ents = admin.get(f"/v1/clients/{cid}/entities").json()
    parent = ents[0]["id"]
    beta = _entity(admin, cid, "Beta Pvt Ltd", parent=parent, pan="AABCB1234C")
    branch = _entity(admin, cid, "Alpha Pune Branch", parent=parent, kind="branch")
    with seeded(admin.firm_id, eid) as db:
        s = Seed(db, admin.firm_id, eid)
        la = s.doc("Alpha_ledger.pdf", "ledger", [["Alpha ledger"]], entity_id=parent)
        lb = s.doc("Beta_ledger.pdf", "ledger", [["Beta ledger"]], entity_id=beta)
        lc = s.doc("Pune_ledger.pdf", "ledger", [["Pune ledger"]], entity_id=branch)
        d = date(2025, 9, 1)
        # exact intercompany pair: Alpha receivable from Beta / Beta payable to Alpha (by PAN and by name)
        a_rec = s.txn(la, "ledger", 10000000, "dr", account_code="IC Receivable", counterparty="Beta Pvt Ltd",
                      tax_id="AABCB1234C", txn_date=d, description="Sale of goods to Beta")
        s.txn(la, "ledger", 10000000, "cr", account_code="Sales", counterparty="Beta Pvt Ltd", txn_date=d,
              description="Sales")
        b_pay = s.txn(lb, "ledger", 10000000, "cr", account_code="IC Payable", counterparty="Alpha Holdings Ltd",
                      txn_date=date(2025, 9, 3), description="Purchase from Alpha")
        s.txn(lb, "ledger", 10000000, "dr", account_code="Purchases", counterparty="Alpha Holdings Ltd", txn_date=d,
              description="Purchases")
        # mismatched pair: Alpha lends 50,000; Beta books 45,000
        a_loan = s.txn(la, "ledger", 5000000, "dr", account_code="Loan to Beta", counterparty="Beta Pvt Ltd",
                       txn_date=d, description="Loan to Beta")
        b_loan = s.txn(lb, "ledger", 4500000, "cr", account_code="Loan from Alpha", counterparty="Alpha Holdings Ltd",
                       txn_date=d, description="Loan from Alpha")
        # one-sided: branch pays Beta, Beta never records it
        c_one = s.txn(lc, "ledger", 1000000, "dr", account_code="Advance to Beta", counterparty="Beta Pvt Ltd",
                      txn_date=d, description="Advance to Beta")
        s.txn(lc, "ledger", 1000000, "cr", account_code="Bank", counterparty="HDFC", txn_date=d, description="Bank")
    r = admin.post(f"/v1/engagements/{eid}/consolidation", json={})
    assert r.status_code == 201, r.text
    wp = r.json()
    summ = wp["summary"]
    assert [x["name"] for x in summ["entities"]] == ["Alpha Holdings Ltd", "Alpha Pune Branch", "Beta Pvt Ltd"]
    assert len(summ["eliminations"]) == 2  # receivable/payable and sales/purchases
    assert {str(a_rec.id), str(b_pay.id)} in [{x["left_txn_id"], x["right_txn_id"]} for x in summ["eliminations"]]
    diffs = {tuple(sorted(d["txn_ids"])): d for d in summ["differences"]}
    loan = diffs[tuple(sorted([str(a_loan.id), str(b_loan.id)]))]
    assert loan["difference_paise"] == 500000 and "₹5,000.00" in loan["explanation"]
    one = diffs[(str(c_one.id),)]
    assert one["difference_paise"] == 1000000 and "no matching entry" in one["explanation"]
    assert wp["manifest"]["verification"]["ok"]
    # independent recomputation: entity nets (Alpha +50,000, Beta -45,000, branch 0); eliminations net to nil
    assert summ["consolidated_total_paise"] == 5000000 - 4500000
    _, wb = load_xlsx(admin, wp["id"])
    assert {"Consolidation summary", "Eliminations", "Consolidation", "IC differences"} <= set(wb.sheetnames)
    # every elimination line is a formula pointing at a linked source cell on an entity sheet
    el_ws = wb["Eliminations"]
    lines = [row for row in el_ws.iter_rows() if row[4].data_type == "f" and str(row[0].value).startswith("IC-")]
    assert len(lines) == 4
    for row in lines:
        cell = row[4]
        assert EVIDENCE_RE.match(cell.hyperlink.target)
        m = re.match(r"=-'([^']+)'!([A-Z]+\d+)$", cell.value)
        assert m, cell.value
        src = wb[m.group(1)][m.group(2)]
        assert src.hyperlink.target == cell.hyperlink.target  # same evidence as the eliminated entry
    grid = wb["Consolidation"]
    accounts = {row[0].value: row for row in grid.iter_rows(min_row=8) if row[0].value}
    assert accounts["IC Receivable"][-1].data_type == "f"  # consolidated column is a formula
    # rerun is reproducible
    rep = admin.post(f"/v1/workpapers/{wp['id']}/reproduce").json()
    assert rep["reproduced"]


def test_F030_manual_pair_and_entity_scope(app):
    admin = new_firm(app)
    e = new_engagement(admin, client_name="Gamma Ltd")
    eid, cid = e["engagement"]["id"], e["client"]["id"]
    parent = admin.get(f"/v1/clients/{cid}/entities").json()[0]["id"]
    sub = _entity(admin, cid, "Delta LLP", parent=parent)
    with seeded(admin.firm_id, eid) as db:
        s = Seed(db, admin.firm_id, eid)
        la = s.doc("G.pdf", "ledger", [["G"]], entity_id=parent)
        lb = s.doc("D.pdf", "ledger", [["D"]], entity_id=sub)
        x = s.txn(la, "ledger", 300000, "dr", account_code="Mgmt fee receivable", counterparty="Unrelated name")
        y = s.txn(lb, "ledger", 300000, "cr", account_code="Mgmt fee payable", counterparty="Someone")
    r = admin.post(f"/v1/engagements/{eid}/consolidation",
                   json={"intercompany": [{"left_txn_id": str(x.id), "right_txn_id": str(y.id), "note": "per agreement"}]})
    assert r.status_code == 201, r.text
    assert r.json()["summary"]["eliminations"][0]["basis"] == "manual"
    bad = admin.post(f"/v1/engagements/{eid}/consolidation",
                     json={"intercompany": [{"left_txn_id": str(x.id), "right_txn_id": str(x.id)}]})
    assert bad.status_code == 422


# ---------------------------------------------------------------- F-038 NL builder

def _composed(code="rent_schedule"):
    return {"code": code, "version": "1.0.0", "name": "Rent paid schedule",
            "description": "Rent receipts and TDS on rent",
            "sheets": [{"name": "Rent", "blocks": [
                {"type": "schedule", "id": "rent_rows", "title": "Rent receipts", "source": "fields",
                 "filter": {"field_key": ["rent_amount"]},
                 "columns": [{"key": "doc", "header": "Receipt", "field": "document"},
                             {"key": "amount", "header": "Rent (₹)", "field": "value_paise", "money": True, "total": True},
                             {"key": "page", "header": "Page", "field": "page_no"}]},
                {"type": "summary", "id": "rent_summary", "title": "Summary", "rows": [
                    {"id": "rent_total", "label": "Total rent paid", "formula": "{rent_rows.total.amount}"},
                    {"id": "rent_annual_x12", "label": "Monthly rent x 12 check", "formula": "{rent_total} * 12"}]}]}]}


def test_F038_nl_builder_draft_validated_before_save_or_export(app, monkeypatch):
    from taxai.ai import gateway
    from taxai.ai.gateway import AIResult
    calls = []
    state = {"draft": _composed()}

    def handler(system, messages, schema, documents):
        calls.append(messages[0]["content"])
        return AIResult(data=copy.deepcopy(state["draft"]), model="offline-composer")
    monkeypatch.setitem(gateway._offline, "compose_template", handler)
    admin = new_firm(app)
    eid = new_engagement(admin)["engagement"]["id"]
    with seeded(admin.firm_id, eid) as db:
        s = Seed(db, admin.firm_id, eid)
        d = s.doc("Rent_receipts.pdf", "rent_receipt", [["Rent receipt April"], ["Rent receipt May"]])
        s.field(d, "rent_amount", 2500000, page=1, snippet="Rent receipt April")
        s.field(d, "rent_amount", 2500000, page=2, snippet="Rent receipt May")
    r = admin.post("/v1/templates/compose", json={"description": "Schedule of rent paid to landlord ABCDE1234F",
                                                  "engagement_id": eid})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ai_draft"] is True and body["label"] == "AI draft"
    assert body["validation"]["ok"] and all(body["validation"]["checks"].values())
    assert body["preview"]["totals"]["rent_total"] == 5000000 and body["preview"]["linked_figures"] >= 2
    assert "ABCDE1234F" not in calls[0]  # identifiers redacted before the AI call
    # invalid drafts: unknown field, bad formula, unresolved source -> cannot be saved
    bad = _composed("bad_schedule")
    bad["sheets"][0]["blocks"][0]["filter"]["field_key"] = ["landlord_bank_balance"]
    bad["sheets"][0]["blocks"][1]["rows"][0]["formula"] = "{rent_rows.total.amount} / 0"
    bad["sheets"][0]["blocks"][1]["rows"][1]["formula"] = "{missing_row} * 12"
    state["draft"] = bad
    body = admin.post("/v1/templates/compose", json={"description": "something broken"}).json()
    checks = body["validation"]["checks"]
    assert not body["validation"]["ok"] and not checks["fields_exist"] and not checks["formulas_compile"] \
        and not checks["sources_resolve"]
    r = admin.post("/v1/marketplace/templates", json={"dsl": bad, "visibility": "private", "origin": "ai_draft"})
    assert r.status_code == 422 and not r.json()["validation"]["ok"]
    # the valid draft can be saved (privately) and then exported, re-validated at export
    r = admin.post("/v1/marketplace/templates", json={"dsl": _composed(), "visibility": "private", "origin": "ai_draft"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "private" and r.json()["reviewed"] is False
    wp = generate(admin, eid, "rent_schedule")
    assert wp.status_code == 201, wp.text
    assert wp.json()["manifest"]["template"]["source"] == "firm" and wp.json()["manifest"]["verification"]["ok"]
    _, wb = load_xlsx(admin, wp.json()["id"])
    assert "DRAFT" in wb["Rent"]["A5"].value


def test_F038_ai_disabled_returns_503(app):
    admin = new_firm(app)
    from taxai.db import tenant_session
    from taxai.models import Firm
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        f = db.get(Firm, uuid.UUID(admin.firm_id))
        f.settings = {**f.settings, "ai_enabled": False}
    assert admin.post("/v1/templates/compose", json={"description": "rent schedule"}).status_code == 503


def test_F038_offline_composer_drafts_valid_templates_without_an_ai_key(app):
    admin = new_firm(app)
    cases = {"Bank statement vs books tie-out for FY 2025-26": ("bank_vs_books", {"bank", "ledger"}),
             "GSTR-2B vs purchase register matching": ("gstr2b_vs_books", {"gstr2b", "purchase"}),
             "Form 16 TDS vs 26AS": ("form16_vs_26as", {"form16", "26as"}),
             "Something we have no keywords for": ("bank_vs_books", {"bank", "ledger"})}
    for text, (recon, kinds) in cases.items():
        r = admin.post("/v1/templates/compose", json={"description": text})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["route"] == "offline" and body["model"] == "offline-keywords" and body["ai_draft"] is True
        assert body["validation"]["ok"], body["validation"]
        blocks = [b for sh in body["draft"]["sheets"] for b in sh["blocks"]]
        assert any(b["type"] == "exceptions" and b["filter"]["recon_kind"] == [recon] for b in blocks)
        assert {k for b in blocks if b["type"] == "schedule" for k in b["filter"]["source_kind"]} == kinds
    r = admin.post("/v1/marketplace/templates", json={"dsl": body["draft"], "visibility": "private", "origin": "ai_draft"})
    assert r.status_code == 201, r.text


def test_F038_invalid_external_draft_falls_back_to_keyword_draft(app, monkeypatch):
    from taxai.ai.gateway import AIResult
    from taxai.workpapers import compose as compose_mod
    bad = {"code": "TDS Schedule", "version": "1", "name": "x", "sheets": [{"name": "S", "blocks": [{"type": "table"}]}]}
    monkeypatch.setattr(compose_mod.gateway, "complete",
                        lambda *a, **kw: AIResult(text=json.dumps(bad), data=bad, model="gemini-x", route="gemini"))
    admin = new_firm(app)
    body = admin.post("/v1/templates/compose", json={"description": "Schedule of TDS by section from Form 26AS"}).json()
    assert body["validation"]["ok"] and body["route"] == "offline" and body["model"] == "offline-keywords"
    assert body["fallback"]["reason"] == "invalid_draft" and body["fallback"]["rejected_route"] == "gemini"
    assert any(e["path"] == "$.code" for e in body["fallback"]["errors"])


# ---------------------------------------------------------------- F-063 marketplace

def test_F063_marketplace_submit_review_publish_versioned(app, monkeypatch):
    author = new_firm(app, "Author & Co")
    curator = new_firm(app, "TaxAI Curators")
    curator_reviewer = invite(app, curator, "reviewer")
    curator_preparer = invite(app, curator, "preparer")
    consumer = new_firm(app, "Consumer LLP")
    monkeypatch.setenv("TAXAI_MARKETPLACE_CURATOR_FIRMS", f"{curator.firm_id}")
    tpl = _composed("rent_marketplace")
    r = author.post("/v1/marketplace/templates", json={"dsl": tpl})
    assert r.status_code == 201, r.text
    sub = r.json()
    assert sub["status"] == "submitted" and sub["reviewed"] is False
    assert "rent_marketplace" not in {t["code"] for t in consumer.get("/v1/templates").json()}
    assert "rent_marketplace" not in {t["code"] for t in consumer.get("/v1/marketplace/templates").json()}
    assert sub["id"] in {t["id"] for t in curator.get("/v1/marketplace/templates").json()}  # review queue
    # reviews: not by the author, not by non-curators, not without approve permission
    assert author.post(f"/v1/marketplace/templates/{sub['id']}/review", json={"decision": "approve"}).status_code == 403
    assert consumer.post(f"/v1/marketplace/templates/{sub['id']}/review", json={"decision": "approve"}).status_code == 403
    assert curator_preparer.post(f"/v1/marketplace/templates/{sub['id']}/review",
                                 json={"decision": "approve"}).status_code == 403
    monkeypatch.setenv("TAXAI_MARKETPLACE_CURATOR_FIRMS", f"{curator.firm_id},{author.firm_id}")
    assert author.post(f"/v1/marketplace/templates/{sub['id']}/review", json={"decision": "approve"}).status_code == 403
    r = curator_reviewer.post(f"/v1/marketplace/templates/{sub['id']}/review",
                              json={"decision": "approve", "notes": "Checked against Rule 2A"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "published" and r.json()["reviewed"] and r.json()["reviewed_at"]
    listed = {t["code"]: t for t in consumer.get("/v1/templates").json()}
    assert listed["rent_marketplace"]["source"] == "marketplace" and listed["rent_marketplace"]["reviewed"]
    assert curator_reviewer.post(f"/v1/marketplace/templates/{sub['id']}/review",
                                 json={"decision": "reject", "notes": "x"}).status_code == 409
    # versioning
    assert author.post("/v1/marketplace/templates", json={"dsl": tpl}).status_code == 409
    v2 = copy.deepcopy(tpl)
    v2["version"] = "1.1.0"
    v2["name"] = "Rent paid schedule (with HRA)"
    r2 = author.post("/v1/marketplace/templates", json={"dsl": v2})
    assert r2.status_code == 201
    assert consumer.post("/v1/marketplace/templates", json={"dsl": {**v2, "version": "2.0.0"}}).status_code == 409
    assert curator_reviewer.post(f"/v1/marketplace/templates/{r2.json()['id']}/review",
                                 json={"decision": "reject"}).status_code == 422  # notes required
    r = curator_reviewer.post(f"/v1/marketplace/templates/{r2.json()['id']}/review",
                              json={"decision": "reject", "notes": "HRA rule not cited"})
    assert r.json()["status"] == "rejected" and r.json()["review_notes"] == "HRA rule not cited"
    assert consumer.get("/v1/templates/rent_marketplace").json()["version"] == "1.0.0"  # rejected v1.1.0 not served
    assert author.get("/v1/marketplace/templates").json()[1]["status"] == "rejected"  # author sees review outcome
    # sandbox: anything but declarative DSL is refused at submission
    evil = copy.deepcopy(tpl)
    evil["code"], evil["version"] = "evil_tpl", "1.0.0"
    evil["sheets"][0]["blocks"][1]["rows"][0]["formula"] = "HYPERLINK(1)"
    evil["macro"] = "Sub AutoOpen()"
    r = author.post("/v1/marketplace/templates", json={"dsl": evil})
    assert r.status_code == 422 and not r.json()["validation"]["checks"]["sandbox"]
    assert author.post("/v1/marketplace/templates", json={"dsl": {**tpl, "code": "bank_tieout"}}).status_code == 409
    # a published template is usable by any firm, with its version frozen in the manifest
    eid = new_engagement(consumer)["engagement"]["id"]
    with seeded(consumer.firm_id, eid) as db:
        s = Seed(db, consumer.firm_id, eid)
        d = s.doc("Rent.pdf", "rent_receipt", [["Rent receipt"]])
        s.field(d, "rent_amount", 1800000)
    wp = generate(consumer, eid, "rent_marketplace").json()
    assert wp["manifest"]["template"] == {"code": "rent_marketplace", "version": "1.0.0",
                                          "dsl_hash": sub["dsl_hash"], "source": "marketplace"}
