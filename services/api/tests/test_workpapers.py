"""WP acceptance tests: F-023 (T-007), F-011/T-003, F-025, F-026, F-027, F-029, F-039 (T-006), F-058, R-03,
template DSL. Core rows (documents, fields, transactions, recon runs, exceptions) are created directly as
fixtures because other modules produce them in production."""
import csv
import hashlib
import io
import re
import uuid
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import select

from helpers import invite, new_engagement, new_firm

UUID_RE = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
EVIDENCE_RE = re.compile(rf"^http://localhost:3000/evidence/(field|transaction)/({UUID_RE})$")


# ---------------------------------------------------------------- fixtures (shared with test_workpapers_v2)

def pdf_pages(pages: list[list[str]]) -> bytes:
    import pymupdf as fitz
    doc = fitz.open()
    for lines in pages:
        page = doc.new_page()
        y = 72
        for line in lines:
            page.insert_text((72, y), line, fontsize=10)
            y += 14
    return doc.tobytes()


class Seed:
    """Writes core-model rows for one engagement inside a tenant session."""

    def __init__(self, db, firm_id, engagement_id):
        self.db, self.firm_id, self.eng = db, uuid.UUID(str(firm_id)), uuid.UUID(str(engagement_id))
        self.row = 0

    def doc(self, name, doc_type, pages, entity_id=None, status="ready"):
        from taxai.models import Document
        from taxai.storage import object_key, store
        data = pdf_pages(pages)
        key = object_key(self.firm_id, "documents")
        store().put(key, data)
        d = Document(firm_id=self.firm_id, engagement_id=self.eng, original_filename=name, storage_key=key,
                     sha256=hashlib.sha256(data).hexdigest(), mime="application/pdf", size_bytes=len(data),
                     status=status, doc_type=doc_type, page_count=len(pages),
                     entity_id=uuid.UUID(str(entity_id)) if entity_id else None)
        self.db.add(d)
        self.db.flush()
        return d

    def field(self, doc, key, paise, page=1, critical=False, status="auto", snippet=None, bbox=None):
        from taxai.models import ExtractedField
        f = ExtractedField(firm_id=self.firm_id, document_id=doc.id, field_key=key, data_type="money", value_paise=paise,
                           value_text=None, confidence=0.97, critical=critical, page_no=page,
                           bbox=bbox or [72.0, 60.0, 300.0, 74.0], snippet=snippet or key, extractor="test",
                           parser_version="form16-1.2", status=status)
        self.db.add(f)
        self.db.flush()
        return f

    def txn(self, doc, kind, amount, direction="cr", page=1, **kw):
        from taxai.models import Transaction
        self.row += 1
        t = Transaction(firm_id=self.firm_id, engagement_id=self.eng, document_id=doc.id, source_kind=kind,
                        row_index=self.row, txn_date=kw.pop("txn_date", date(2025, 6, 1 + self.row % 27)),
                        description=kw.pop("description", f"{kind} row {self.row}"), amount_paise=amount,
                        direction=direction, page_no=page, bbox=[50.0, 80.0, 500.0, 92.0],
                        parser_version=kw.pop("parser_version", f"{kind}-1.0"), extra=kw.pop("extra", {}), **kw)
        self.db.add(t)
        self.db.flush()
        return t

    def run(self, kind, rule_pack="IN-ITA1961-FY2025-26@1.0.0", matches=()):
        from taxai.models import Match, ReconRun
        r = ReconRun(firm_id=self.firm_id, engagement_id=self.eng, kind=kind, rule_pack=rule_pack,
                     engine_version="recon-1.0", input_hash="h" * 64, summary={})
        self.db.add(r)
        self.db.flush()
        for a, b in matches:
            self.db.add(Match(firm_id=self.firm_id, run_id=r.id, left_txn_id=a.id, right_txn_id=b.id, match_type="exact"))
        self.db.flush()
        return r

    def exc(self, run, kind, severity, amount, left=None, right=None, status="open", reason=None):
        from taxai.models import ReconException
        x = ReconException(firm_id=self.firm_id, run_id=run.id, engagement_id=self.eng,
                           stable_key=hashlib.sha256(f"{run.id}{kind}{amount}{left}".encode()).hexdigest(), kind=kind,
                           severity=severity, amount_paise=amount, left_txn_id=left.id if left else None,
                           right_txn_id=right.id if right else None, status=status, reason=reason,
                           disposition="explained" if status != "open" else None)
        self.db.add(x)
        self.db.flush()
        return x

    def checklist(self, code, label, status="received", required=True):
        from taxai.models import ChecklistItem
        from helpers import clear_auto_checklist, mark_explicit_checklist
        clear_auto_checklist(self.db, self.eng)
        i = ChecklistItem(firm_id=self.firm_id, engagement_id=self.eng, code=code, label=label, required=required,
                          status=status)
        self.db.add(i)
        self.db.flush()
        mark_explicit_checklist(i.id)
        return i


def seeded(firm_id, engagement_id):
    from taxai.db import tenant_session
    return tenant_session(uuid.UUID(str(firm_id)))


def seed_income_tax(firm_id, engagement_id, *, critical_status="confirmed", high_exc_status="resolved") -> dict:
    """Form 16 + 26AS + AIS with a reconciliation run. Returns ids/values for assertions."""
    with seeded(firm_id, engagement_id) as db:
        s = Seed(db, firm_id, engagement_id)
        f16 = s.doc("Form16_FY2025-26.pdf", "form16", [["FORM 16 PART B", "Gross salary 12,00,000.00"],
                                                         ["Tax deducted at source on salary 1,25,000.50"]])
        gross = s.field(f16, "gross_salary", 120000000, page=1, snippet="Gross salary 12,00,000.00")
        tds = s.field(f16, "tds_on_salary", 12500050, page=2, critical=True, status=critical_status,
                      snippet="Tax deducted at source on salary 1,25,000.50")
        as26 = s.doc("Form26AS.pdf", "form26as", [["FORM 26AS", "192 ACME PVT LTD 1,25,000.50"],
                                                    ["194A STATE BANK 4,523.00"]])
        t192 = s.txn(as26, "26as", 120000000, section="192", tax_paise=12500050, counterparty="ACME PVT LTD",
                     tax_id="MUMA12345B", description="192 ACME PVT LTD 1,25,000.50", page=1)
        t194 = s.txn(as26, "26as", 4523000, section="194A", tax_paise=452300, counterparty="STATE BANK",
                     tax_id="MUMS99999C", description="194A STATE BANK 4,523.00", page=2)
        ais = s.doc("AIS.pdf", "ais", [["ANNUAL INFORMATION STATEMENT", "SAL Salary 12,00,000.00",
                                        "SFT-005 Interest 45,230.00"]])
        a1 = s.txn(ais, "ais", 120000000, section="SAL", counterparty="ACME PVT LTD", description="Salary", page=1)
        a2 = s.txn(ais, "ais", 4600000, section="SFT-005", counterparty="STATE BANK", description="Interest", page=1)
        run = s.run("form16_vs_26as", matches=[(t192, a1)])
        low = s.exc(run, "amount_mismatch", "low", 77000, left=a2, right=t194, reason="=HYPERLINK(\"x\")")
        high = s.exc(run, "missing_in_books", "high", 4523000, left=t194, status=high_exc_status,
                     reason="interest booked in next year" if high_exc_status != "open" else None)
        s.checklist("form16", "Form 16 from employer")
        s.checklist("ais", "Annual Information Statement")
        return {"gross": str(gross.id), "tds": str(tds.id), "t192": str(t192.id), "t194": str(t194.id),
                "high": str(high.id), "low": str(low.id), "docs": [str(f16.id), str(as26.id), str(ais.id)],
                "run": str(run.id)}


@pytest.fixture
def it_case(app):
    admin = new_firm(app)
    e = new_engagement(admin)
    eid = e["engagement"]["id"]
    ids = seed_income_tax(admin.firm_id, eid)
    return admin, eid, ids, e


def generate(actor, eid, code="income_tax_summary"):
    return actor.post(f"/v1/engagements/{eid}/workpapers", json={"template_code": code})


def load_xlsx(actor, wp_id):
    r = actor.get(f"/v1/workpapers/{wp_id}/xlsx")
    assert r.status_code == 200, r.text
    return r.content, load_workbook(io.BytesIO(r.content))


# ---------------------------------------------------------------- template DSL

def test_builtin_templates_versioned_and_listed(app):
    from taxai.workpapers import dsl, templates
    a = new_firm(app)
    r = a.get("/v1/templates")
    assert r.status_code == 200
    got = {t["code"]: t for t in r.json()}
    for code in ("income_tax_summary", "bank_tieout", "tds_schedule", "gst_2b_schedule"):
        assert got[code]["version"] == "1.0.0" and got[code]["source"] == "builtin" and got[code]["reviewed"]
        assert dsl.validate(templates.builtins()[code])["ok"]
    d = a.get("/v1/templates/bank_tieout").json()
    assert d["dsl"]["sheets"][0]["blocks"][0]["type"] == "tieout"
    assert a.get("/v1/templates/nope").status_code == 404


def test_template_dsl_sandboxed_validator_rejects_bad_templates():
    from taxai.workpapers import dsl, templates
    base = templates.builtins()["tds_schedule"]

    def variant(mut):
        import copy
        t = copy.deepcopy(base)
        mut(t)
        return dsl.validate(t)

    def summary_row(t):
        return t["sheets"][0]["blocks"][1]["rows"][0]

    r = variant(lambda t: t.__setitem__("python", "import os"))
    assert not r["ok"] and not r["checks"]["sandbox"]
    r = variant(lambda t: summary_row(t).__setitem__("formula", "WEBSERVICE(1)"))
    assert not r["checks"]["formulas_compile"]
    r = variant(lambda t: summary_row(t).__setitem__("formula", "{tds_rows.total.amount} + 100"))
    assert not r["checks"]["formulas_compile"]  # money constants cannot be typed into a template
    r = variant(lambda t: summary_row(t).__setitem__("label", "=cmd|' /C calc'!A0"))
    assert not r["checks"]["sandbox"]
    r = variant(lambda t: summary_row(t).__setitem__("formula", "{no_such_row}"))
    assert not r["checks"]["sources_resolve"]
    r = variant(lambda t: t["sheets"][0]["blocks"][0]["columns"][0].__setitem__("field", "secret_column"))
    assert not r["checks"]["fields_exist"]
    r = variant(lambda t: t["sheets"][0]["blocks"][0]["filter"].__setitem__("source_kind", ["bitcoin"]))
    assert not r["checks"]["sources_resolve"]
    r = variant(lambda t: t["sheets"][0]["blocks"][1]["rows"].extend([
        {"id": "loop_a", "label": "A", "formula": "{loop_b}"}, {"id": "loop_b", "label": "B", "formula": "{loop_a}"}]))
    assert not r["checks"]["formulas_compile"] and "circular" in str(r["errors"])
    r = variant(lambda t: t["sheets"][0]["blocks"].append({"type": "macro", "id": "m"}))
    assert not r["checks"]["sandbox"]
    assert dsl.validate("not a template")["ok"] is False


# ---------------------------------------------------------------- F-023 / T-007

def test_F023_T007_formulas_verified_and_totals_match_engine(it_case):
    from taxai.workpapers import verify
    admin, eid, ids, _ = it_case
    r = generate(admin, eid)
    assert r.status_code == 201, r.text
    wp = r.json()
    v = wp["manifest"]["verification"]
    assert v["ok"] and v["errors"] == [] and v["formulas_checked"] >= 10 and v["assertions_checked"] == v["formulas_checked"]
    data, wb = load_xlsx(admin, wp["id"])
    assert {"Summary", "Form 16", "26AS", "AIS", "Exceptions", "Documents", "Sources"} <= set(wb.sheetnames)
    # Independent re-check: no error literals; every formula parses and evaluates with our checker.
    ev = verify._Evaluator(wb)
    totals = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                assert not (isinstance(c.value, str) and "#REF" in c.value), f"{ws.title}!{c.coordinate}"
                if c.data_type == "f":
                    totals[(ws.title, c.row)] = ev.cell(ws.title, c.row, c.column)
    summary = wb["Summary"]
    labels = {summary.cell(row=r, column=1).value: r for r in range(1, summary.max_row + 1)}
    def at(label):
        return totals[("Summary", labels[label])] * 100
    assert at("Gross salary per Form 16") == 120000000
    assert at("TDS on salary per Form 16") == 12500050
    assert at("TDS on salary per Form 26AS (s.192)") == 12500050
    assert at("Difference (Form 16 less 26AS)") == 0
    assert at("Total TDS credit per Form 26AS") == 12500050 + 452300
    assert at("AIS less Form 26AS (items to explain)") == (120000000 + 4600000) - (120000000 + 4523000)
    # Totals are live formulas, not typed numbers.
    assert str(summary.cell(row=labels["Total TDS credit per Form 26AS"], column=2).value).startswith("=")


def test_T007_checker_rejects_broken_formulas(it_case):
    from taxai.workpapers import engine, inputs, verify, xlsx
    from taxai.workpapers.templates import builtins
    admin, eid, ids, _ = it_case
    from taxai.db import tenant_session
    from taxai.models import Engagement
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        snap = inputs.load(db, db.get(Engagement, uuid.UUID(eid)))
    model = engine.build(builtins()["income_tax_summary"], snap)
    art = xlsx.render(model, {"state": "draft", "generated_at": "2026-01-01T00:00:00"}, "http://localhost:3000")
    assert verify.check(art.data, art.assertions, art.formula_cells)["ok"]

    def tamper(fn):
        wb = load_workbook(io.BytesIO(art.data))
        fn(wb)
        buf = io.BytesIO()
        wb.save(buf)
        return verify.check(buf.getvalue(), art.assertions, art.formula_cells)

    def first_total(wb, sheet="26AS"):
        ws = wb[sheet]
        for row in ws.iter_rows():
            for c in row:
                m = re.match(r"=SUM\([A-Z]+(\d+):[A-Z]+(\d+)\)", str(c.value))
                if c.data_type == "f" and m and int(m.group(2)) > int(m.group(1)):
                    return c
    def ref_error(wb):
        first_total(wb).value = "=SUM(#REF!)"
    def off_by_one(wb):  # range that drops the last row: total no longer equals the engine
        c = first_total(wb)
        m = re.match(r"=SUM\(([A-Z]+)(\d+):([A-Z]+)(\d+)\)", c.value)
        c.value = f"=SUM({m.group(1)}{m.group(2)}:{m.group(3)}{int(m.group(4)) - 1})"
    def missing_sheet(wb):
        first_total(wb).value = "='Nope'!A1+1"
    def injected(wb):
        wb["Documents"]["A20"] = "=1+1"
    for fn, needle in ((ref_error, "#REF!"), (off_by_one, "engine total"), (missing_sheet, "missing sheet"),
                       (injected, "unexpected formula")):
        rep = tamper(fn)
        assert not rep["ok"] and any(needle in e["message"] for e in rep["errors"]), (fn.__name__, rep["errors"])


# ---------------------------------------------------------------- T-003 / F-011

def test_T003_every_exported_number_traceable(it_case):
    from taxai.db import tenant_session
    from taxai.models import Document, ExtractedField, ReconException, Transaction
    admin, eid, ids, _ = it_case
    wp = generate(admin, eid).json()
    _, wb = load_xlsx(admin, wp["id"])
    src = wb["Sources"]
    hdr = [c.value for c in src[7]]
    rows = {}
    for r in src.iter_rows(min_row=8, values_only=True):
        rec = dict(zip(hdr, r))
        rows[(rec["Sheet"], rec["Cell"])] = rec
    linked = {}
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    numeric = isinstance(c.value, (int, float, Decimal)) and not isinstance(c.value, bool)
                    if not numeric:
                        continue
                    assert c.hyperlink is not None, f"untraceable number {ws.title}!{c.coordinate}={c.value}"
                    m = EVIDENCE_RE.match(c.hyperlink.target)
                    assert m, c.hyperlink.target
                    kind, rid = m.group(1), uuid.UUID(m.group(2))
                    s = rows[(ws.title, c.coordinate)]
                    assert s["Ref id"] == str(rid)
                    paise = int(Decimal(str(c.value)) * 100)
                    if kind == "field":
                        obj = db.get(ExtractedField, rid)
                        allowed = {obj.value_paise, obj.page_no * 100}
                        assert s["Snippet"] == obj.snippet
                    else:
                        obj = db.get(Transaction, rid)
                        allowed = {obj.amount_paise, obj.tax_paise, obj.balance_paise, obj.page_no * 100}
                        allowed |= {x.amount_paise for x in db.scalars(select(ReconException).where(
                            (ReconException.left_txn_id == rid) | (ReconException.right_txn_id == rid)))}
                    assert paise in allowed, (ws.title, c.coordinate, paise, allowed)
                    doc = db.get(Document, obj.document_id)
                    assert s["Document"] == doc.original_filename and s["Page"] == str(obj.page_no)
                    assert s["BBox (pt)"] == ",".join(f"{b:.1f}" for b in obj.bbox)
                    linked[(ws.title, c.coordinate)] = rid
    assert len(linked) >= 8
    # Every formula resolves only to linked numbers or other formulas.
    from taxai.workpapers import verify
    def leaves(sheet, coord, seen=()):
        cell = wb[sheet][coord]
        if cell.data_type != "f":
            if isinstance(cell.value, (int, float)):
                assert (sheet, coord) in linked
            return
        node = verify.parse(cell.value[1:], sheet)
        for ref in verify._refs(node):
            if ref[0] == "cell":
                cells = [(ref[2], ref[3])]
            else:
                cells = [(r, c) for r in range(ref[2], ref[4] + 1) for c in range(ref[3], ref[5] + 1)]
            from openpyxl.utils import get_column_letter
            for r, c in cells:
                leaves(ref[1], f"{get_column_letter(c)}{r}")
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if c.data_type == "f":
                    leaves(ws.title, c.coordinate)


# ---------------------------------------------------------------- F-029

def test_F029_tax_year_and_regulation_on_every_sheet(app):
    admin = new_firm(app)
    old = new_engagement(admin, fy="2025-26")
    new = new_engagement(admin, fy="2026-27", client_name="Asha Rao")
    assert new["engagement"]["tax_law"] == "ITA2025"
    for e, year, reg in ((old, "Financial year 2025-26 (Assessment year 2026-27)", "Income-tax Act, 1961 (ITA1961)"),
                         (new, "Tax year 2026-27", "Income-tax Act, 2025 (ITA2025)")):
        eid = e["engagement"]["id"]
        seed_income_tax(admin.firm_id, eid)
        wp = generate(admin, eid, "tds_schedule").json()
        _, wb = load_xlsx(admin, wp["id"])
        for ws in wb.worksheets:
            head = " ".join(str(ws.cell(row=r, column=1).value) for r in range(1, 6))
            assert year in head and reg in head and "tds_schedule v1.0.0" in head and "DRAFT" in head, ws.title
        sched = admin.get(f"/v1/engagements/{eid}/schedules/tds").json()
        assert sched["tax_year_label"] == year and sched["tax_law"] == e["engagement"]["tax_law"]
        texts = [c.get("value") for sh in sched["sheets"] for row in sh["rows"] for c in row]
        if e is new:
            assert any("s.393 [old s.194A]" in str(t) for t in texts)
        else:
            assert "Interest other than interest on securities" in texts


def test_F029_gst_2b_schedule(app):
    admin = new_firm(app)
    e = new_engagement(admin)
    eid = e["engagement"]["id"]
    with seeded(admin.firm_id, eid) as db:
        s = Seed(db, admin.firm_id, eid)
        g = s.doc("GSTR2B_2025-06.pdf", "gstr2b", [["GSTR-2B June 2025"]])
        p = s.doc("Purchase_register.pdf", "purchase_register", [["Purchase register"]])
        for doc, kind in ((g, "gstr2b"), (p, "purchase")):
            s.txn(doc, kind, 1000000, "dr", tax_id="27AAAPL1234C1ZV", reference="INV-1", tax_paise=180000,
                  extra={"igst_paise": 180000})
            s.txn(doc, kind, 500000, "dr", tax_id="29AABCU9603R1ZM", reference="INV-9", tax_paise=90000,
                  extra={"cgst_paise": 45000, "sgst_paise": 45000})
        s.txn(g, "gstr2b", 200000, "dr", tax_id="07AAACR5055K1Z9", reference="INV-77", tax_paise=36000,
              extra={"igst_paise": 36000})
        s.run("gstr2b_vs_books", rule_pack="IN-GST-FY2025-26@1.0.0")
    r = admin.get(f"/v1/engagements/{eid}/schedules/gst")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["template_code"] == "gst_2b_schedule" and body["rule_packs"] == ["IN-GST-FY2025-26@1.0.0"]
    names = {c["name"]: c["value"] for sh in body["sheets"] for row in sh["rows"] for c in row if c.get("name")}
    assert names["gst_2b.total.tax"] == 306000 and names["purchases.total.tax"] == 270000
    assert names["itc_difference"] == 36000 and names["gst_2b.total.igst"] == 216000
    wp = generate(admin, eid, "gst_2b_schedule")
    assert wp.status_code == 201 and wp.json()["manifest"]["verification"]["ok"]


# ---------------------------------------------------------------- R-03 export gate

def test_R03_export_blocked_until_critical_items_resolved(app):
    from taxai.db import tenant_session
    from taxai.models import AuditEvent, ExtractedField, ReconException
    from taxai.workpapers import service
    admin = new_firm(app)
    eid = new_engagement(admin)["engagement"]["id"]
    ids = seed_income_tax(admin.firm_id, eid, critical_status="needs_review", high_exc_status="open")
    r = generate(admin, eid)
    assert r.status_code == 409
    reasons = r.json()["reasons"]
    assert any(ids["tds"] in x and "tds_on_salary" in x for x in reasons)
    assert any(ids["high"] in x and "high" in x for x in reasons)
    assert not any(ids["low"] in x for x in reasons)  # low severity does not block
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        with pytest.raises(service.ExportBlocked):
            service.generate(db, uuid.UUID(admin.firm_id), uuid.UUID(eid), "income_tax_summary", None)
        assert db.scalar(select(AuditEvent).where(AuditEvent.action == "workpaper.export_blocked"))
        db.get(ExtractedField, uuid.UUID(ids["tds"])).status = "confirmed"
    r = generate(admin, eid)
    assert r.status_code == 409 and len(r.json()["reasons"]) == 1
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        x = db.get(ReconException, uuid.UUID(ids["high"]))
        x.status, x.reason = "resolved", "booked in FY 2026-27"
    assert generate(admin, eid).status_code == 201


# ---------------------------------------------------------------- F-058 reproduce

def test_F058_reproduce_with_frozen_versions(it_case):
    admin, eid, ids, _ = it_case
    wp = generate(admin, eid).json()
    m = wp["manifest"]
    assert m["template"]["code"] == "income_tax_summary" and m["template"]["version"] == "1.0.0"
    assert m["frozen"]["rule_packs"] == ["IN-ITA1961-FY2025-26@1.0.0"]
    assert set(m["frozen"]["parser_versions"]) == {"form16-1.2", "26as-1.0", "ais-1.0"}
    assert m["engine_version"] and len(m["input_hash"]) == 64 and m["tax_law"] == "ITA1961"
    r = admin.post(f"/v1/workpapers/{wp['id']}/reproduce").json()
    assert r["reproduced"] and r["xlsx_sha256"]["match"] and r["content_hash"]["match"] and r["input_hash"]["match"]
    assert r["live_inputs_changed_since_generation"] is False
    original = admin.get(f"/v1/workpapers/{wp['id']}/xlsx").content
    assert hashlib.sha256(original).hexdigest() == r["xlsx_sha256"]["expected"]
    with seeded(admin.firm_id, eid) as db:  # live data drifts after generation
        s = Seed(db, admin.firm_id, eid)
        d = s.doc("late_26AS.pdf", "form26as", [["late"]])
        s.txn(d, "26as", 100000, section="194J", tax_paise=10000)
    r = admin.post(f"/v1/workpapers/{wp['id']}/reproduce").json()
    assert r["reproduced"] and r["live_inputs_changed_since_generation"] is True


# ---------------------------------------------------------------- F-027 binder

def test_F027_binder_bookmarked_indexed_matches_engagement(it_case):
    import pymupdf as fitz
    from taxai.db import tenant_session
    from taxai.models import Document
    from taxai.storage import store
    admin, eid, ids, _ = it_case
    wp = generate(admin, eid).json()
    r = admin.get(f"/v1/workpapers/{wp['id']}/binder")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    pdf = PdfReader(io.BytesIO(r.content))
    index = wp["manifest"]["outputs"]["draft"]["binder_index"]
    assert len(pdf.pages) == index["pages"]
    titles = [o.title if not isinstance(o, list) else None for o in pdf.outline]
    for t in ("Cover and index", "Summary", "Form 16", "26AS", "AIS", "Exceptions", "Documents", "Exception log",
              "Sources index", "Source documents"):
        assert t in titles, t
    children = next(o for o in pdf.outline if isinstance(o, list))
    assert {c.title for c in children} == {"Form16_FY2025-26.pdf", "Form26AS.pdf", "AIS.pdf"}
    index_text = pdf.pages[0].extract_text() + pdf.pages[1].extract_text()
    with tenant_session(uuid.UUID(admin.firm_id)) as db:
        docs = {str(d.id): d for d in db.scalars(select(Document).where(Document.engagement_id == uuid.UUID(eid)))}
        assert {d["document_id"] for d in index["documents"]} == set(docs)
        for d in index["documents"]:
            orig = fitz.open(stream=store().get(docs[d["document_id"]].storage_key), filetype="pdf")
            assert d["pages"] == orig.page_count
            assert f"{d['start_page']}-{d['start_page'] + d['pages'] - 1}" in index_text and d["name"] in index_text
            for i in range(orig.page_count):
                first_line = orig[i].get_text().splitlines()[0]
                assert first_line in pdf.pages[d["start_page"] - 1 + i].extract_text()
    # Sources index points each linked figure at the binder page of its evidence.
    form16 = next(d for d in index["documents"] if d["name"] == "Form16_FY2025-26.pdf")
    tds_page = form16["start_page"] + 1  # tds_on_salary is on page 2
    src_text = "".join(pdf.pages[i].extract_text() for i in range(index["pages"]) if "Sources index" in
                       pdf.pages[i].extract_text()[:200])
    assert re.search(rf"Form16_FY2025-26\.pdf\s*2\s*{tds_page}\b", src_text), src_text[:2000]
    assert "Tax deducted at source on salary" in pdf.pages[tds_page - 1].extract_text()
    assert "DRAFT" in pdf.pages[0].extract_text() and "Income-tax Act, 1961" in pdf.pages[-1].extract_text()


# ---------------------------------------------------------------- exceptions CSV

def test_exceptions_csv_export(it_case):
    admin, eid, ids, _ = it_case
    wp = generate(admin, eid).json()
    r = admin.get(f"/v1/workpapers/{wp['id']}/exceptions.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    by_id = {x["exception_id"]: x for x in rows}
    assert set(by_id) == {ids["high"], ids["low"]}
    assert by_id[ids["high"]]["amount_paise"] == "4523000" and by_id[ids["high"]]["amount_inr"] == "45230.00"
    assert by_id[ids["high"]]["left_evidence_url"].endswith(f"/evidence/transaction/{ids['t194']}")
    assert by_id[ids["low"]]["reason"].startswith("'=")  # CSV formula injection neutralised


# ---------------------------------------------------------------- F-025 completeness

def test_F025_completeness_components_and_critical_gaps_cap_score(app):
    admin = new_firm(app)
    eid = new_engagement(admin)["engagement"]["id"]
    seed_income_tax(admin.firm_id, eid)
    good = admin.get(f"/v1/engagements/{eid}/completeness").json()
    comp = good["components"]
    for k in ("matched", "reviewed", "unreviewed", "missing", "critical_gaps", "open_exceptions", "subscores", "weights"):
        assert k in comp
    assert comp["matched"] == 1 and comp["reviewed"] == 1 and comp["unreviewed"] == 0 and comp["missing"] == []
    assert comp["critical_gaps"] == [] and good["capped"] is False and good["score"] > 50
    with seeded(admin.firm_id, eid) as db:
        s = Seed(db, admin.firm_id, eid)
        d = s.doc("Rent_receipts.pdf", "rent_receipt", [["rent"]])
        f = s.field(d, "rent_paid", 24000000, critical=True, status="needs_review")
        miss = s.checklist("bank_statement", "Bank statements for the year", status="missing")
    bad = admin.get(f"/v1/engagements/{eid}/completeness").json()
    gaps = bad["components"]["critical_gaps"]
    assert bad["score"] <= 50 and bad["cap"] == 50 and bad["components"]["unreviewed"] == 1
    assert {g["ref_id"] for g in gaps} == {str(f.id), str(miss.id)}
    assert bad["components"]["missing"][0]["code"] == "bank_statement"
    assert "critical gap" in bad["explanation"]


# ---------------------------------------------------------------- F-039 / T-006

def test_F039_T006_maker_checker_four_eyes(app):
    from taxai import hooks
    events = []
    hooks.on("workpaper_status_changed")(lambda db, wp: events.append((str(wp.id), wp.status)))
    admin = new_firm(app)  # firm_admin has approve permission; four_eyes defaults to on
    reviewer = invite(app, admin, "reviewer")
    preparer = invite(app, admin, "preparer")
    eid = new_engagement(admin)["engagement"]["id"]
    seed_income_tax(admin.firm_id, eid)
    wp = generate(admin, eid).json()
    wid = wp["id"]
    assert wp["status"] == "prepared" and wp["label"] == "DRAFT"
    assert admin.post(f"/v1/workpapers/{wid}/approve").status_code == 409  # must be submitted first
    assert admin.post(f"/v1/workpapers/{wid}/submit").json()["status"] == "in_review"
    r = admin.post(f"/v1/workpapers/{wid}/approve")
    assert r.status_code == 403 and "four-eyes" in r.json()["detail"]  # T-006: author cannot self-approve
    assert preparer.post(f"/v1/workpapers/{wid}/approve").status_code == 403  # no approve permission
    assert reviewer.post(f"/v1/workpapers/{wid}/reject", json={"reason": ""}).status_code == 422
    r = reviewer.post(f"/v1/workpapers/{wid}/reject", json={"reason": "tie 26AS interest first"})
    assert r.json()["status"] == "rejected"
    _, wb = load_xlsx(admin, wid)
    assert "DRAFT" in wb["Summary"]["A5"].value
    assert admin.post(f"/v1/workpapers/{wid}/submit").json()["status"] == "in_review"
    r = reviewer.post(f"/v1/workpapers/{wid}/approve")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "approved" and body["label"] == "APPROVED" and body["approved_by"] == reviewer.user_id
    assert [x["action"] for x in body["reviews"]] == ["submitted", "rejected", "submitted", "approved"]
    _, wb = load_xlsx(admin, wid)
    for ws in wb.worksheets:
        assert ws["A5"].value.startswith("APPROVED by Reviewer"), ws.title
    assert body["manifest"]["outputs"]["approved"]["verification"]["ok"]
    pdf = PdfReader(io.BytesIO(admin.get(f"/v1/workpapers/{wid}/binder").content))
    assert "APPROVED" in pdf.pages[0].extract_text() and "DRAFT" not in pdf.pages[0].extract_text()
    rep = admin.post(f"/v1/workpapers/{wid}/reproduce").json()
    assert rep["rendition"] == "approved" and rep["reproduced"]
    assert [s for i, s in events if i == wid] == ["prepared", "in_review", "rejected", "in_review", "approved"]
    actions = [a["action"] for a in admin.get(f"/v1/audit?entity_type=workpaper&entity_id={wid}").json()]
    for a in ("workpaper.generated", "workpaper.submitted", "workpaper.self_approval_blocked", "workpaper.rejected",
              "workpaper.approved", "workpaper.xlsx_downloaded", "workpaper.reproduced"):
        assert a in actions, a
    # With four_eyes off, the preparer may approve their own work.
    assert admin.patch("/v1/firm/settings", json={"four_eyes": False}).status_code == 200
    wp2 = generate(admin, eid).json()
    assert wp2["version"] == 2
    admin.post(f"/v1/workpapers/{wp2['id']}/submit")
    assert admin.post(f"/v1/workpapers/{wp2['id']}/approve").status_code == 200


# ---------------------------------------------------------------- F-026 roll-forward

def test_F026_roll_forward_stale_until_current_year_verified(app):
    admin = new_firm(app)
    prior = new_engagement(admin, fy="2024-25")
    cid = prior["client"]["id"]
    pid = prior["engagement"]["id"]
    cur = admin.post("/v1/engagements", json={"client_id": cid, "name": "ITR 2025-26", "financial_year": "2025-26"}).json()
    seed_income_tax(admin.firm_id, pid)
    with seeded(admin.firm_id, pid) as db:
        s = Seed(db, admin.firm_id, pid)
        d = s.doc("Ledger_FY24.pdf", "ledger", [["ledger"]])
        for _ in range(3):
            s.txn(d, "ledger", 50000, "dr", counterparty="Tata Power", account_code="Electricity")
        s.txn(d, "ledger", 50000, "dr", counterparty="Tata Power", account_code="Repairs")
    assert admin.post(f"/v1/engagements/{pid}/workpaper-notes",
                      json={"title": "Salary", "body": "Single employer; HRA claimed"}).status_code == 201
    assert generate(admin, pid).status_code == 201
    r = admin.post(f"/v1/engagements/{cur['id']}/roll-forward", json={"from_engagement_id": pid})
    assert r.status_code == 200, r.text
    body = r.json()
    kinds = {i["kind"] for i in body["items"]}
    assert kinds == {"template", "schedule", "account_mapping"} and all(i["stale"] for i in body["items"])
    mapping = next(i for i in body["items"] if i["kind"] == "account_mapping")
    assert mapping["payload"]["account_code"] == "Electricity" and mapping["payload"]["occurrences"] == 3
    assert body["notes"][0]["stale"] and body["notes"][0]["body"] == "Single employer; HRA claimed"
    sched = next(i for i in body["items"] if i["key"] == "income_tax_summary:as26_all")
    assert sched["payload"]["prior_totals"]["tds"] == 12500050 + 452300
    # rerun is idempotent
    again = admin.post(f"/v1/engagements/{cur['id']}/roll-forward", json={"from_engagement_id": pid}).json()
    assert len(again["items"]) == len(body["items"]) and len(again["notes"]) == 1
    assert admin.get(f"/v1/engagements/{cur['id']}").json()["prior_engagement_id"] == pid
    # stale drafts are visible in the workbook and in the completeness score
    seed_cur = None
    comp = admin.get(f"/v1/engagements/{cur['id']}/completeness").json()
    assert comp["components"]["stale_rollforward"] == len(body["items"]) + 1
    assert admin.post(f"/v1/roll-forward/{sched['id']}/verify").status_code == 409  # no current-year values yet
    seed_cur = seed_income_tax(admin.firm_id, cur["id"])
    wp = generate(admin, cur["id"]).json()
    _, wb = load_xlsx(admin, wp["id"])
    rf = wb["Roll-forward"]
    vals = [c.value for row in rf.iter_rows() for c in row if c.value is not None]
    assert any("STALE" in str(v) for v in vals)
    assert any(c.hyperlink is not None for row in rf.iter_rows() for c in row if isinstance(c.value, (int, float)))
    assert wp["manifest"]["verification"]["ok"]
    r = admin.post(f"/v1/roll-forward/{sched['id']}/verify")
    assert r.status_code == 200 and r.json()["stale"] is False
    assert r.json()["current"]["totals"]["tds"] == 12500050 + 452300
    assert admin.post(f"/v1/roll-forward/{sched['id']}/verify").status_code == 409
    note_id = again["notes"][0]["id"]
    assert admin.post(f"/v1/workpaper-notes/{note_id}/verify").json()["stale"] is False
    left = admin.get(f"/v1/engagements/{cur['id']}/roll-forward").json()["stale_count"]
    assert left == len(body["items"]) - 1 and seed_cur


# ---------------------------------------------------------------- isolation

def test_workpapers_tenant_isolated(it_case, app):
    admin, eid, ids, _ = it_case
    wp = generate(admin, eid).json()
    other = new_firm(app, "Other & Co")
    assert other.get(f"/v1/workpapers/{wp['id']}").status_code == 404
    assert other.get(f"/v1/workpapers/{wp['id']}/xlsx").status_code == 404
    assert other.post(f"/v1/engagements/{eid}/workpapers", json={"template_code": "bank_tieout"}).status_code == 404
    cl = invite(app, admin, "client", client_id=it_case[3]["client"]["id"])
    assert cl.get(f"/v1/workpapers/{wp['id']}").status_code == 403
