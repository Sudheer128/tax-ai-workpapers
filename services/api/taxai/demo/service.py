"""Anonymous synthetic trial (F-001, F-004, F-059; T-010; guardrail G-01).

3 actions: POST /demo/start -> POST /demo/{engagement_id}/run-sample -> GET /demo/{engagement_id}/download.
Demo firms (`firms.is_demo`) have no MFA and no signup, accept only the synthetic sample pack
(never real uploads), and are purged 24 h after creation.
"""
import importlib
import time
import uuid
from datetime import datetime, timedelta, timezone

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from taxai import audit
from taxai.config import get_settings
from taxai.db import set_context
from taxai.demo.models import DemoSession
from taxai.hooks import fire
from taxai.models import (
    AuthSession, Base, Client, Document, Engagement, Firm, JobRun, Membership, User, Workpaper, utcnow,
)
from taxai.security import hash_password, new_token, token_hash
from taxai.storage import store

DEMO_TTL = timedelta(hours=24)
DEMO_FY = "2025-26"
STEPS = ("upload", "analyze", "download")
# Reconciliations worth running for the document types present in the sample pack.
# ais_vs_books / 26as_vs_books are deliberately not run: they compare AIS / 26AS income against income
# ledgers in the books, and the sample's only books are a bank-account ledger (`ledger` covers both), so
# they would report every bank movement as "missing in AIS". The salaried demo's TDS check is
# form16_vs_26as instead.
RECON_KINDS = [
    ("bank_vs_books", {"bank_statement", "ledger"}),
    ("form16_vs_26as", {"form16", "form26as"}),
    ("gstr2b_vs_books", {"gstr2b", "purchase_register"}),
]


class DemoSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXAI_DEMO_", env_file=".env", extra="ignore")
    # workpaper template used for the demo; the WP module's `DEMO_TEMPLATE_CODE` takes precedence
    template_code: str = "income_tax_summary"
    max_starts_per_ip_hour: int = 20


class DemoError(Exception):
    pass


def _optional(module: str):
    """Import another module's service lazily; None when it is not installed (yet)."""
    try:
        return importlib.import_module(module)
    except ImportError as e:  # ModuleNotFoundError, or a module disabled via sys.modules[name] = None
        if e.name is None or module.startswith(e.name):
            return None
        raise


def start(db: Session, anon_id: str | None = None, utm: dict | None = None) -> dict:
    hexid = uuid.uuid4().hex
    firm = Firm(name="Demo workspace (synthetic)", slug=f"demo-{hexid[:12]}", is_demo=True,
                settings={"require_mfa": False, "four_eyes": False, "ai_enabled": True, "demo": True},
                theme={})
    user = User(email=f"demo-{hexid}@demo.invalid", name="Demo visitor", password_hash=hash_password(new_token()))
    db.add_all([firm, user])
    db.flush()
    set_context(db, firm.id, user.id)
    db.add(Membership(firm_id=firm.id, user_id=user.id, role="firm_admin"))
    client = Client(firm_id=firm.id, name="Asha Synthetic (demo client)", client_type="individual")
    db.add(client)
    db.flush()
    e = Engagement(firm_id=firm.id, client_id=client.id, name=f"ITR FY {DEMO_FY} (synthetic demo)",
                   financial_year=DEMO_FY, engagement_type="income_tax", tax_law="ITA1961", created_by=user.id)
    db.add(e)
    db.flush()
    fire("engagement_created", db, e)
    ds = DemoSession(firm_id=firm.id, engagement_id=e.id, anon_id=anon_id,
                     steps={s: {"status": "pending"} for s in STEPS})
    db.add(ds)
    tok = new_token()
    ttl = min(timedelta(hours=get_settings().session_ttl_hours), DEMO_TTL)
    db.add(AuthSession(token_hash=token_hash(tok), user_id=user.id, firm_id=firm.id, mfa_passed=True,
                       expires_at=datetime.now(timezone.utc) + ttl))
    audit.record(db, firm.id, user.id, "demo.started", "firm", firm.id)
    from taxai.analytics.events import track
    track(db, "demo_started", {**(utm or {}), "is_demo": True}, firm_id=firm.id, anon_id=anon_id)
    return {"token": tok, "firm_id": str(firm.id), "engagement_id": str(e.id), "client_id": str(client.id),
            "expires_at": (utcnow() + DEMO_TTL).isoformat(),
            "synthetic": True, "steps": list(STEPS)}


def session_for(db: Session, engagement_id: uuid.UUID) -> DemoSession:
    ds = db.scalar(select(DemoSession).where(DemoSession.engagement_id == engagement_id))
    if ds is None:
        raise DemoError("not a demo engagement")
    return ds


def _set_step(ds: DemoSession, step: str, status: str, **detail) -> None:
    steps = dict(ds.steps or {})
    steps[step] = {"status": status, "at": utcnow().isoformat(), **detail}
    ds.steps = steps


def _ingest_sample(c, e: Engagement, ds: DemoSession) -> list[dict]:
    from taxai.documents.api import ingest
    from taxai.documents.scanning import ScanError
    synthetic = _optional("taxai.synthetic")
    if synthetic is None:
        raise DemoError("synthetic sample generator is not installed")
    files = synthetic.generate("demo")
    declared = []
    for sf in files:
        try:
            with c.db.begin_nested():
                d = ingest(c, e.id, sf.filename, sf.data, "demo")
            declared.append({"document_id": str(d.id), "filename": sf.filename, "declared_type": sf.doc_type, "ok": True})
        except ScanError as err:
            declared.append({"filename": sf.filename, "declared_type": sf.doc_type, "ok": False, "error": str(err)})
    return declared


def _process_now(c, e: Engagement) -> None:
    """Commit the intake, then make sure each document's processing job has run (inline or in-process)."""
    from taxai.jobs import run_job
    c.db.commit()  # dispatches jobs (inline in tests / single-process; Redis otherwise)
    set_context(c.db, c.firm_id, c.user_id)
    doc_ids = [str(d) for (d,) in c.db.execute(select(Document.id).where(Document.engagement_id == e.id))]
    pending = [jr.id for jr in c.db.scalars(select(JobRun).where(JobRun.kind == "process_document",
                                                                  JobRun.status.in_(("queued", "failed"))))
               if jr.payload.get("document_id") in doc_ids]
    c.db.commit()
    for jid in pending:
        run_job(jid, c.firm_id)
    set_context(c.db, c.firm_id, c.user_id)
    c.db.expire_all()


def run_sample(c, engagement_id: uuid.UUID) -> dict:
    t0 = time.monotonic()
    e = c.db.get(Engagement, engagement_id)
    ds = session_for(c.db, engagement_id)
    st = dict(ds.steps or {})
    # Step 1: upload (idempotent: the pack is ingested once per demo)
    if st.get("upload", {}).get("status") != "done":
        files = _ingest_sample(c, e, ds)
        _set_step(ds, "upload", "done" if any(f["ok"] for f in files) else "error", files=files)
        _process_now(c, e)
        ds = session_for(c.db, engagement_id)
    files = ds.steps["upload"].get("files", [])
    docs = list(c.db.scalars(select(Document).where(Document.engagement_id == e.id)))
    present = {d.doc_type for d in docs if d.doc_type} | {f["declared_type"] for f in files if f.get("ok")}
    # Step 2: analyze (deterministic reconciliations)
    recon = _optional("taxai.recon.service")
    runs = []
    if recon is None:
        _set_step(ds, "analyze", "unavailable", detail="reconciliation engine not installed")
    else:
        for kind, needs in RECON_KINDS:
            if needs <= present:
                try:
                    with c.db.begin_nested():
                        r = recon.run_reconciliation(c.db, c.firm_id, e.id, kind, c.user_id)
                    runs.append({"kind": kind, "ok": True, "run_id": str(r.id), "summary": r.summary})
                except Exception as err:  # one failing reconciliation never hides the others
                    runs.append({"kind": kind, "ok": False, "error": f"{type(err).__name__}: {err}"[:300]})
        _set_step(ds, "analyze", "done" if any(r["ok"] for r in runs) else ("error" if runs else "skipped"), runs=runs)
    # Step 3: workpaper (download is the third user action)
    wps = _optional("taxai.workpapers.service")
    wp_status: dict = {"status": "fallback", "detail": "workpaper engine not installed; download exports the demo data"}
    if wps is not None:
        code = getattr(wps, "DEMO_TEMPLATE_CODE", None) or DemoSettings().template_code
        blocked = getattr(wps, "ExportBlocked", ())
        try:
            with c.db.begin_nested():
                wp = wps.generate(c.db, c.firm_id, e.id, code, c.user_id)
            ds.workpaper_id = wp.id
            from taxai.billing.service import meter_workpaper
            meter_workpaper(c.db, wp)
            wp_status = {"status": "ready", "workpaper_id": str(wp.id), "template_code": code}
        except blocked as err:
            wp_status = {"status": "blocked", "reasons": list(getattr(err, "reasons", [str(err)]))}
    result = wp_status.pop("status")
    _set_step(ds, "download", "ready" if result in ("ready", "fallback") else result, workpaper=result, **wp_status)
    duration_ms = int((time.monotonic() - t0) * 1000)
    from taxai.analytics.events import track
    track(c.db, "sample_run", {"doc_count": len(docs), "duration_ms": duration_ms, "is_demo": True},
          firm_id=c.firm_id, anon_id=ds.anon_id)
    return status(c.db, ds)


def status(db: Session, ds: DemoSession) -> dict:
    docs = list(db.scalars(select(Document).where(Document.engagement_id == ds.engagement_id).order_by(Document.created_at)))
    return {"engagement_id": str(ds.engagement_id), "synthetic": True,
            "steps": [{"step": s, **(ds.steps or {}).get(s, {"status": "pending"})} for s in STEPS],
            "documents": [{"id": str(d.id), "filename": d.original_filename, "doc_type": d.doc_type, "status": d.status,
                           "page_count": d.page_count} for d in docs],
            "workpaper_id": str(ds.workpaper_id) if ds.workpaper_id else None,
            "download_url": f"/v1/demo/{ds.engagement_id}/download"}


def download(c, engagement_id: uuid.UUID) -> tuple[bytes, str, str]:
    from taxai.demo.workbook import from_engagement
    ds = session_for(c.db, engagement_id)
    data, source = None, "fallback"
    if ds.workpaper_id:
        wp = c.db.get(Workpaper, ds.workpaper_id)
        if wp and wp.xlsx_key:
            data, source = store().get(wp.xlsx_key), "workpaper"
    if data is None:
        if (ds.steps or {}).get("upload", {}).get("status") != "done":
            raise DemoError("run the sample first")
        data = from_engagement(c.db, engagement_id)
    _set_step(ds, "download", "done", source=source)
    secs = int((utcnow() - ds.started_at).total_seconds() * 1000)
    from taxai.analytics.events import track
    track(c.db, "demo_export", {"duration_ms": secs, "source": source, "is_demo": True}, firm_id=c.firm_id, anon_id=ds.anon_id)
    track(c.db, "export_downloaded", {"is_demo": True}, firm_id=c.firm_id, anon_id=ds.anon_id)
    audit.record(c.db, c.firm_id, c.user_id, "demo.downloaded", "engagement", engagement_id, after={"source": source})
    return data, "TaxAI-demo-workpaper-SYNTHETIC.xlsx", source


# ---------------------------------------------------------------- purge

def purge(db: Session, firm_id: uuid.UUID, now: datetime | None = None) -> dict:
    """Delete a demo firm's data, blobs and visitor accounts once it is older than 24 h. Leaves a tombstone
    firm row (no data) that the scheduler removes outside the job, since job bookkeeping lives under it."""
    f = db.get(Firm, firm_id)
    now = now or datetime.now(timezone.utc)
    if f is None or not f.is_demo:
        return {"purged": False, "reason": "not a demo firm"}
    if f.created_at > now - DEMO_TTL:
        return {"purged": False, "reason": "younger than 24h"}
    blobs = 0
    for (k,) in db.execute(select(Document.storage_key)):
        store().delete(k)
        blobs += 1
    for w in db.scalars(select(Workpaper)):
        for k in (w.xlsx_key, w.binder_key):
            if k:
                store().delete(k)
                blobs += 1
    user_ids = [m.user_id for m in db.scalars(select(Membership))]
    from taxai.registry import import_all
    import_all()
    keep = {"firms", "job_runs", "audit_events", "memberships"}
    for t in reversed(Base.metadata.sorted_tables):
        if "firm_id" in t.c and t.name not in keep:
            db.execute(t.delete().where(t.c.firm_id == firm_id))
    db.execute(text("delete from memberships where firm_id = :f"), {"f": firm_id})
    demo_users = [u for u in user_ids if (db.get(User, u) or User(email="")).email.endswith("@demo.invalid")]
    for u in demo_users:
        db.execute(text("delete from users where id = :u"), {"u": u})  # cascades auth sessions
    f.settings = {**(f.settings or {}), "purged": True, "purged_at": now.isoformat()}
    audit.record(db, firm_id, None, "demo.purged", "firm", firm_id, after={"blobs": blobs, "users": len(demo_users)})
    return {"purged": True, "blobs": blobs, "users": len(demo_users)}
