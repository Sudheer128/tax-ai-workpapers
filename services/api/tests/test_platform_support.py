"""Shared helpers and fakes for the PLATFORM test suites (no tests in this file)."""
import io
import sys
import types
import uuid
from dataclasses import dataclass, field

from openpyxl import Workbook


def tsession(firm_id):
    from taxai.db import tenant_session
    return tenant_session(uuid.UUID(str(firm_id)))


def upload(actor, eid, files: list[tuple[str, bytes]], **kw):
    return actor.post(f"/v1/engagements/{eid}/documents",
                      files=[("files", (n, d, "text/csv")) for n, d in files], **kw)


def csv(tag: str = "") -> bytes:
    return f"date,description,amount\n2025-04-01,row {tag} {uuid.uuid4().hex[:6]},100.00\n".encode()


def classify_by_filename(monkeypatch):
    """Test-only pipeline stage: doc_type from the filename prefix (e.g. 'form16_x.csv' -> form16)."""
    from taxai import pipeline
    from taxai.models import Document
    known = ["bank_statement", "form26as", "form16", "ais", "tis", "ledger", "salary_slip", "gstr2b",
             "purchase_register", "sales_register", "investment_proof", "rent_receipt", "capital_gains", "invoice"]

    def fn(db, doc: Document, state):
        name = doc.original_filename.lower()
        for k in sorted(known, key=len, reverse=True):
            if name.startswith(k):
                doc.doc_type = k
                return
    pipeline.stages()  # import plugin stages first
    monkeypatch.setitem(pipeline._stages, "t_classify", pipeline.Stage(45, "t_classify", fn))


# ---------------------------------------------------------------- fakes for other engineers' modules

@dataclass
class SyntheticFile:
    filename: str
    data: bytes
    doc_type: str
    truth: dict = field(default_factory=dict)


def fake_generate(pack: str, seed: int = 1, fy: str = "2025-26"):
    assert pack == "demo"
    return [
        SyntheticFile("bank_statement_SYNTHETIC.csv", b"date,description,debit,credit\n2025-04-03,NEFT SALARY ACME,,85500.00\n", "bank_statement"),
        SyntheticFile("ledger_SYNTHETIC.csv", b"date,account,debit,credit\n2025-04-03,Salary,85500.00,\n", "ledger"),
        SyntheticFile("form26as_SYNTHETIC.csv", b"tan,section,amount,tds\nBLRA00000A,192,1026000.00,98000.00\n", "form26as"),
    ]


class ExportBlocked(Exception):
    def __init__(self, reasons):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def fake_run_reconciliation(db, firm_id, engagement_id, kind, actor_id):
    from taxai.models import ReconException, ReconRun
    run = ReconRun(firm_id=firm_id, engagement_id=engagement_id, kind=kind, rule_pack="IN-TEST", engine_version="t1",
                   input_hash="0" * 64, summary={"matched": 1, "exceptions": 1}, created_by=actor_id)
    db.add(run)
    db.flush()
    db.add(ReconException(firm_id=firm_id, run_id=run.id, engagement_id=engagement_id, stable_key=uuid.uuid4().hex,
                          kind="amount_mismatch", severity="medium", amount_paise=60_000))
    db.flush()
    return run


def fake_wp_generate(db, firm_id, engagement_id, template_code, actor_id):
    from taxai.hooks import fire
    from taxai.models import Workpaper
    from taxai.storage import object_key, store
    wb = Workbook()
    wb.active.title = "Workpaper"
    wb.active["A1"] = "FAKE WORKPAPER (synthetic)"
    buf = io.BytesIO()
    wb.save(buf)
    key = object_key(firm_id, "workpapers")
    store().put(key, buf.getvalue())
    wp = Workpaper(firm_id=firm_id, engagement_id=engagement_id, template_code=template_code, template_version="1",
                   xlsx_key=key, prepared_by=actor_id, manifest={"totals_check": {"ok": True}})
    db.add(wp)
    db.flush()
    fire("workpaper_status_changed", db, wp)
    return wp


def _module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


def install_fakes(monkeypatch, *, recon=True, workpapers=True, blocked: list[str] | None = None):
    """Stand-ins for taxai.synthetic / taxai.recon.service / taxai.workpapers.service (built by other engineers)."""
    monkeypatch.setitem(sys.modules, "taxai.synthetic", _module("taxai.synthetic", generate=fake_generate,
                                                                SyntheticFile=SyntheticFile))
    if recon:
        if "taxai.recon" not in sys.modules:
            monkeypatch.setitem(sys.modules, "taxai.recon", _module("taxai.recon"))
        monkeypatch.setitem(sys.modules, "taxai.recon.service",
                            _module("taxai.recon.service", run_reconciliation=fake_run_reconciliation))
    else:
        monkeypatch.setitem(sys.modules, "taxai.recon.service", None)
    if workpapers:
        def gen(*a, **k):
            if blocked:
                raise ExportBlocked(blocked)
            return fake_wp_generate(*a, **k)
        if "taxai.workpapers" not in sys.modules:
            monkeypatch.setitem(sys.modules, "taxai.workpapers", _module("taxai.workpapers"))
        monkeypatch.setitem(sys.modules, "taxai.workpapers.service",
                            _module("taxai.workpapers.service", generate=gen, ExportBlocked=ExportBlocked))
    else:
        monkeypatch.setitem(sys.modules, "taxai.workpapers.service", None)
