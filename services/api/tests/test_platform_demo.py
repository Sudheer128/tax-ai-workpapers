"""PLATFORM demo / trial: F-001, F-004, F-059, T-010, guardrail G-01, 24 h purge."""
import io
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import text

from helpers import Actor, new_engagement, new_firm
from test_platform_support import csv, install_fakes, tsession, upload


def _start(app, **body):
    http = TestClient(app)
    r = http.post("/v1/demo/start", json=body or None)
    assert r.status_code == 200, r.text
    out = r.json()
    return Actor(app, out["token"], out["firm_id"]), out


def test_T010_anonymous_demo_completes_in_three_actions(app, monkeypatch):
    install_fakes(monkeypatch)
    # Action 1: start (no signup, no MFA)
    demo, out = _start(app, anon_id="visitor-12345678")
    eid = out["engagement_id"]
    me = demo.get("/v1/auth/me").json()
    assert me["firm"]["is_demo"] is True and me["role"] == "firm_admin"
    # Action 2: run the synthetic sample (upload -> analyze)
    r = demo.post(f"/v1/demo/{eid}/run-sample")
    assert r.status_code == 200, r.text
    steps = {s["step"]: s for s in r.json()["steps"]}
    assert steps["upload"]["status"] == "done" and len(steps["upload"]["files"]) == 3
    assert steps["analyze"]["status"] == "done"
    # 26as_vs_books / ais_vs_books are not run by the demo: its only books are a bank-account ledger
    # (the real-pack version of this test is tests/test_integration_e2e.py)
    assert {x["kind"] for x in steps["analyze"]["runs"]} == {"bank_vs_books"}
    assert steps["download"]["status"] == "ready" and r.json()["workpaper_id"]
    docs = demo.get(f"/v1/engagements/{eid}/documents").json()
    assert len(docs) == 3 and all(d["source"] == "demo" and d["status"] in ("ready", "needs_review") for d in docs)
    # Action 3: download the workbook
    r = demo.get(f"/v1/demo/{eid}/download")
    assert r.status_code == 200 and r.headers["x-taxai-source"] == "workpaper"
    wb = load_workbook(io.BytesIO(r.content))
    assert "FAKE WORKPAPER" in wb.active["A1"].value
    status = demo.get(f"/v1/demo/{eid}").json()
    assert [s["status"] for s in status["steps"]] == ["done", "done", "done"]
    # rerun is idempotent: the pack is not ingested twice
    demo.post(f"/v1/demo/{eid}/run-sample")
    assert len(demo.get(f"/v1/engagements/{eid}/documents").json()) == 3


def test_F004_demo_works_without_recon_or_workpaper_modules(app, monkeypatch):
    install_fakes(monkeypatch, recon=False, workpapers=False)
    demo, out = _start(app)
    eid = out["engagement_id"]
    steps = {s["step"]: s for s in demo.post(f"/v1/demo/{eid}/run-sample").json()["steps"]}
    assert steps["analyze"]["status"] == "unavailable" and steps["download"]["status"] == "ready"
    r = demo.get(f"/v1/demo/{eid}/download")
    assert r.status_code == 200 and r.headers["x-taxai-source"] == "fallback"
    wb = load_workbook(io.BytesIO(r.content))
    assert {"Summary", "Documents", "Transactions", "Exceptions", "Checklist"} <= set(wb.sheetnames)
    assert "SYNTHETIC" in wb["Summary"]["A2"].value
    assert wb["Documents"].max_row == 4  # header + 3 synthetic files


def test_F004_export_blocked_reasons_surface_in_steps(app, monkeypatch):
    install_fakes(monkeypatch, blocked=["2 critical fields need review"])
    demo, out = _start(app)
    steps = {s["step"]: s for s in demo.post(f"/v1/demo/{out['engagement_id']}/run-sample").json()["steps"]}
    assert steps["download"]["status"] == "blocked" and steps["download"]["reasons"] == ["2 critical fields need review"]


def test_G01_demo_refuses_real_uploads(app, monkeypatch):
    install_fakes(monkeypatch)
    demo, out = _start(app)
    eid = out["engagement_id"]
    r = upload(demo, eid, [("my_bank.csv", csv())])
    assert r.status_code == 403 and "synthetic" in r.json()["detail"]
    assert demo.get(f"/v1/engagements/{eid}/documents").json() == []
    # Defence in depth: a non-demo source that bypasses the upload hook is rejected by pipeline stage 12.
    from taxai.deps import Ctx
    from taxai.documents.api import ingest
    with tsession(out["firm_id"]) as db:
        c = Ctx(db, uuid.UUID(demo.get("/v1/auth/me").json()["user"]["id"]), uuid.UUID(out["firm_id"]), "firm_admin",
                None, uuid.uuid4())
        doc_id = ingest(c, uuid.UUID(eid), "real.csv", csv(), "email").id
    d = demo.get(f"/v1/documents/{doc_id}").json()
    assert d["status"] == "rejected" and "synthetic" in d["error"]


def test_demo_endpoints_refuse_real_firms(app, monkeypatch):
    install_fakes(monkeypatch)
    a = new_firm(app)
    eid = new_engagement(a)["engagement"]["id"]
    assert a.post(f"/v1/demo/{eid}/run-sample").status_code == 403


def test_demo_firms_purged_after_24h(app, monkeypatch):
    install_fakes(monkeypatch, recon=False, workpapers=False)
    from taxai.retention.scheduler import run_daily
    demo, out = _start(app)
    eid, fid = out["engagement_id"], uuid.UUID(out["firm_id"])
    demo.post(f"/v1/demo/{eid}/run-sample")
    keys = [d["id"] for d in demo.get(f"/v1/engagements/{eid}/documents").json()]
    assert keys
    # younger than 24 h: untouched
    assert run_daily(only={fid})["demo_purge"] == 0
    with tsession(fid) as db:
        db.execute(text("update firms set created_at = now() - interval '25 hours' where id = :f"), {"f": fid})
        storage_keys = [k for (k,) in db.execute(text("select storage_key from documents"))]
    assert run_daily(only={fid})["demo_purge"] == 1
    assert demo.get("/v1/auth/me").status_code == 401  # visitor account and session gone
    with tsession(fid) as db:
        assert db.execute(text("select count(*) from documents")).scalar() == 0
        assert db.execute(text("select count(*) from engagements")).scalar() == 0
    from taxai.storage import store
    for k in storage_keys:
        try:
            store().get(k)
            raise AssertionError("blob still present")
        except FileNotFoundError:
            pass
    assert run_daily(only={fid})["tombstones_removed"] == 1
    with tsession(fid) as db:
        assert db.execute(text("select count(*) from firms where id = :f"), {"f": fid}).scalar() == 0


def test_F059_public_sample_workbook_without_signup(app):
    http = TestClient(app)
    r = http.get("/v1/public/sample-workbook")
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    assert "/demo" in r.headers["x-taxai-cta"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Start here", "Bank vs Books", "26AS vs Books", "Exceptions", "Checklist"]
    start = "\n".join(str(c.value) for c in wb["Start here"]["A"] if c.value)
    assert "SYNTHETIC" in start and "/demo" in start and "/signup" in start
    b = wb["Bank vs Books"]
    assert isinstance(b["C4"].value, int) and b["E4"].value == "=C4/100"  # integer paise + formulas
    assert any(str(c.value).startswith("=SUM(") for c in b[10])
    assert b["I4"].value and b["J4"].value == 1  # evidence pointers
    assert wb["Exceptions"].max_row >= 5


def test_demo_start_throttled_per_ip(app, monkeypatch):
    from taxai.demo import api as demo_api
    monkeypatch.setattr(demo_api, "_starts", {"testclient": [datetime.now(timezone.utc).timestamp()] * 20})
    monkeypatch.setattr(demo_api, "_starts", __import__("collections").defaultdict(list, demo_api._starts))
    assert TestClient(app).post("/v1/demo/start").status_code == 429


def test_demo_start_has_no_mfa_and_expires_within_a_day(app):
    _, out = _start(app)
    exp = datetime.fromisoformat(out["expires_at"])
    assert exp - datetime.now(timezone.utc) <= timedelta(hours=24, minutes=1)
    assert out["synthetic"] is True and out["steps"] == ["upload", "analyze", "download"]
