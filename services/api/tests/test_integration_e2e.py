"""Cross-module integration (integrator): real synthetic packs through the real pipeline
(core scan -> docai -> parsers -> docai routing), RECON, WP and the PLATFORM demo, offline AI. No fakes.

- bank_vs_books on the `bank_vs_books` pack finds exactly the discrepancies planted in its truth labels
  (ledger rows are the books view, so the rule pack's `direction: opposite` holds).
- T-010 for real: anonymous demo = start -> run-sample -> download, and the download is a real workpaper.
- The demo workpaper: every exported number links to evidence that holds that number, and every formula total
  equals the engine (reproduce + formula checker), with `totals_check` recorded for the KPI.
- `obsolete` exceptions do not block exports or appear in AI suggestions; only `open` ones do.
"""
import io
import re
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select

from helpers import Actor, new_engagement, new_firm
from taxai.db import tenant_session
from taxai.models import ExtractedField, Match, ReconException, Transaction, Workpaper
from taxai.synthetic import generate

UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
EVIDENCE_RE = re.compile(rf"/evidence/(field|transaction)/({UUID_RE})$")


def _upload(actor, eid, files):
    r = actor.post(f"/v1/engagements/{eid}/documents", files=[("files", (f.filename, f.data, f.mime)) for f in files])
    assert r.status_code == 200 and all(x["ok"] for x in r.json()["results"]), r.text
    return [x["document"] for x in r.json()["results"]]


# ---------------------------------------------------------------- RECON x parsers sign convention

def test_bank_vs_books_finds_exactly_the_planted_discrepancies(app):
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    files = generate("bank_vs_books")
    bank = next(f for f in files if f.filename.startswith("KSB_current_statement") and not f.truth.get("duplicate_of")
                and not f.truth.get("version_of"))
    ledger = next(f for f in files if f.doc_type == "ledger" and f.filename.endswith(".csv"))
    _upload(a, eid, [bank, ledger])
    run = a.post(f"/v1/engagements/{eid}/reconciliations", json={"kind": "bank_vs_books"})
    assert run.status_code == 201, run.text
    excs = a.get(f"/v1/engagements/{eid}/exceptions").json()

    def row(e, side):
        t = e[f"{side}_txn"]
        return t["row_index"] if t else None

    got = sorted((e["kind"], row(e, "left"), row(e, "right"), e["amount_paise"]) for e in excs)
    want, ambiguous = [], None
    for d in ledger.truth["discrepancies"]:
        k = d["kind"]
        if k == "missing_in_books":
            want.append(("missing_in_books", d["bank_row"], None, d["bank_amount_paise"]))
        elif k == "missing_in_bank":
            want.append(("missing_in_bank", None, d["ledger_row"], d["ledger_amount_paise"]))
        elif k == "amount_mismatch":  # paired by counterparty; the exception amount is the difference
            want.append(("amount_mismatch", d["bank_row"], d["ledger_row"], d["diff_paise"]))
        elif k == "date_shift_outside_window":  # beyond every window: unmatched on both sides
            want.append(("missing_in_books", d["bank_row"], None, d["bank_amount_paise"]))
            want.append(("missing_in_bank", None, d["ledger_row"], d["bank_amount_paise"]))
        elif k == "ambiguous_near_match":
            ambiguous = d
        else:
            assert k == "date_shift_within_window", k  # matched within the ±3 day window: no exception
    # ambiguous near match: the same-day ledger row is matched, the extra books entry is reported
    amb = [x for x in got if x[0] == "missing_in_bank" and x[2] in ambiguous["ledger_rows"]]
    assert len(amb) == 1 and amb[0][3] == ambiguous["bank_amount_paise"], got
    want.append(amb[0])
    assert got == sorted(want)
    # direction: bank deposits (cr) matched books debits (dr) and vice versa
    with tenant_session(uuid.UUID(a.firm_id)) as db:
        pairs = db.execute(select(Match.left_txn_id, Match.right_txn_id).where(Match.run_id == uuid.UUID(run.json()["id"]))).all()
        assert len(pairs) > 50
        for l_id, r_id in pairs:
            assert {db.get(Transaction, l_id).direction, db.get(Transaction, r_id).direction} == {"dr", "cr"}


# ---------------------------------------------------------------- PLATFORM demo end to end

@pytest.fixture(scope="module")
def demo_run(app):
    http = TestClient(app)
    out = http.post("/v1/demo/start", json={"anon_id": "e2e-visitor-0001"}).json()
    demo = Actor(app, out["token"], out["firm_id"])
    eid = out["engagement_id"]
    r = demo.post(f"/v1/demo/{eid}/run-sample")  # action 2
    assert r.status_code == 200, r.text
    return demo, eid, r.json()


def test_T010_real_demo_completes_upload_analyze_export_in_three_actions(demo_run):
    demo, eid, ran = demo_run
    steps = {s["step"]: s for s in ran["steps"]}
    files = generate("demo")
    assert steps["upload"]["status"] == "done" and len(steps["upload"]["files"]) == len(files)
    docs = demo.get(f"/v1/engagements/{eid}/documents").json()
    assert len(docs) == len(files) and all(d["source"] == "demo" for d in docs)
    assert {d["doc_type"] for d in docs} == {f.doc_type for f in files}  # real classification + parsers
    assert all(d["status"] in ("ready", "needs_review") for d in docs)
    assert steps["analyze"]["status"] == "done" and all(x["ok"] for x in steps["analyze"]["runs"])
    assert {x["kind"] for x in steps["analyze"]["runs"]} == {"bank_vs_books", "form16_vs_26as"}
    assert steps["download"]["status"] == "ready", steps["download"]
    assert steps["download"]["template_code"] == "income_tax_summary" and ran["workpaper_id"]
    r = demo.get(f"/v1/demo/{eid}/download")  # action 3
    assert r.status_code == 200 and r.headers["x-taxai-source"] == "workpaper"
    assert [s["status"] for s in demo.get(f"/v1/demo/{eid}").json()["steps"]] == ["done", "done", "done"]


def test_demo_workpaper_numbers_have_evidence_and_totals_match_engine(demo_run):
    demo, eid, ran = demo_run
    comp = demo.get(f"/v1/engagements/{eid}/completeness").json()
    assert 0 <= comp["score"] <= 100 and not comp["components"]["critical_gaps"]
    assert comp["components"]["open_exceptions"]["critical"] == comp["components"]["open_exceptions"]["high"] == 0
    wid = ran["workpaper_id"]
    r = demo.get(f"/v1/workpapers/{wid}/xlsx")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    firm = uuid.UUID(demo.firm_id)
    checked = 0
    with tenant_session(firm) as db:
        for ws in wb.worksheets:
            if ws.title == "Sources":
                continue
            for line in ws.iter_rows():
                for c in line:
                    v = c.value
                    if isinstance(v, str) and v.startswith("="):
                        continue  # formulas: proven against the engine below
                    if not isinstance(v, (int, float, Decimal)) or isinstance(v, bool):
                        continue
                    assert c.hyperlink is not None, f"number without evidence {ws.title}!{c.coordinate}={v}"
                    m = EVIDENCE_RE.search(c.hyperlink.target)
                    assert m, c.hyperlink.target
                    kind, rid = m.group(1), uuid.UUID(m.group(2))
                    obj = db.get(ExtractedField if kind == "field" else Transaction, rid)
                    assert obj is not None and obj.document_id is not None
                    paise = int(Decimal(str(v)) * 100)
                    allowed = ({obj.value_paise} if kind == "field" else
                               {obj.amount_paise, obj.tax_paise, obj.balance_paise})
                    if obj.page_no is not None:
                        allowed.add(obj.page_no * 100)  # page-number column
                    if kind == "transaction":
                        allowed |= {x.amount_paise for x in db.scalars(select(ReconException).where(
                            (ReconException.left_txn_id == rid) | (ReconException.right_txn_id == rid)))}
                    assert paise in allowed, (ws.title, c.coordinate, paise, allowed)
                    # evidence is a page box (PDF) or a row/cell reference (CSV / XLSX / JSON / TXT)
                    snippet = obj.snippet if kind == "field" else (obj.extra or {}).get("snippet")
                    assert (obj.page_no and obj.bbox) or (obj.extra or {}).get("source_ref") or snippet
                    checked += 1
        wp = db.get(Workpaper, uuid.UUID(wid))
        manifest = wp.manifest
    assert checked > 0
    assert manifest["verification"]["ok"] and manifest["verification"]["assertions_checked"] > 0
    assert manifest["totals_check"]["ok"] is True  # read by the mismatched-total KPI
    rep = demo.post(f"/v1/workpapers/{wid}/reproduce").json()
    assert rep["reproduced"] and rep["verification"]["ok"], rep


def test_obsolete_exceptions_do_not_block_exports_or_feed_ai_suggestions(demo_run):
    demo, eid, _ = demo_run
    with tenant_session(uuid.UUID(demo.firm_id)) as db:
        x = db.scalars(select(ReconException).where(ReconException.engagement_id == uuid.UUID(eid),
                                                    ReconException.status == "open")).first()
        x.status, x.severity = "obsolete", "critical"  # no longer occurs on rerun (RECON)
        xid = str(x.id)
    r = demo.post(f"/v1/engagements/{eid}/workpapers", json={"template_code": "bank_tieout"})
    assert r.status_code == 201, r.text
    sugg = demo.get(f"/v1/engagements/{eid}/evidence-suggestions")
    if sugg.status_code == 200:
        assert xid not in sugg.text
    with tenant_session(uuid.UUID(demo.firm_id)) as db:
        db.get(ReconException, uuid.UUID(xid)).status = "open"  # the same item open again blocks
    r = demo.post(f"/v1/engagements/{eid}/workpapers", json={"template_code": "bank_tieout"})
    assert r.status_code == 409 and xid in r.text
