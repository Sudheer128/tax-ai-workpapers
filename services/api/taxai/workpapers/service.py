"""Workpaper generation, export gate (R-03), maker-checker (F-039), reproduction (F-058), CSV export.

Public interface (API contract):
    generate(db, firm_id, engagement_id, template_code, actor_id) -> Workpaper
    raises ExportBlocked(reasons) when critical fields await review or critical/high exceptions are open.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.config import get_settings
from taxai.hooks import fire
from taxai.models import Engagement, Firm, User, Workpaper
from taxai.storage import object_key, store
from taxai.workpapers import ENGINE_VERSION, binder, dsl, engine, inputs, readiness, templates, verify, xlsx
from taxai.workpapers.engine import rupees
from taxai.workpapers.models import WorkpaperReview

BLOCKING_SEVERITIES = ("critical", "high")
# Template the anonymous demo (PLATFORM, taxai.demo.service) generates for its salaried-individual sample pack.
DEMO_TEMPLATE_CODE = "income_tax_summary"


class ExportBlocked(Exception):
    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


class WorkflowError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class NoData(Exception):
    """Every schedule of the template would be empty for this engagement."""
    def __init__(self, check: dict):
        super().__init__("no data for this template")
        self.check = check


class TemplateInvalid(Exception):
    def __init__(self, report: dict):
        super().__init__("template failed validation")
        self.report = report


class VerificationFailed(Exception):
    def __init__(self, report: dict):
        super().__init__("exported workbook failed formula verification")
        self.report = report


# ---------------------------------------------------------------- gate (R-03)

def gate(snap: dict) -> list[str]:
    reasons = []
    for f in snap["fields"]:
        if f["critical"] and f["status"] == "needs_review":
            reasons.append(f"critical field '{f['field_key']}' in {f['document']} (page {f['page_no'] or '?'}) "
                           f"needs review [field {f['id']}]")
    for x in snap["exceptions"]:
        if x["status"] == "open" and x["severity"] in BLOCKING_SEVERITIES:
            reasons.append(f"{x['severity']} exception '{x['kind']}' ({x.get('recon_kind')}) for "
                           f"{rupees(x['amount_paise'])} is open [exception {x['id']}]")
    return reasons


# ---------------------------------------------------------------- building

def build_model(spec: dict, snap: dict):
    if spec["builder"] == "dsl":
        return engine.build(spec["template"], snap)
    if spec["builder"] == "consolidation":
        from taxai.workpapers.consolidation import build
        return build(spec["params"], snap)
    raise ValueError(f"unknown builder {spec['builder']}")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def render_outputs(model, snap: dict, label: dict, manifest: dict) -> dict:
    """XLSX -> formula checker (must pass) -> binder. Pure function of (model, snapshot, label, manifest)."""
    art = xlsx.render(model, label, manifest["web_origin"])
    report = verify.check(art.data, art.assertions, art.formula_cells)
    if not report["ok"]:
        raise VerificationFailed(report)
    pdf, index = binder.render(model, snap, label, manifest, art.sources, lambda d: store().get(d["storage_key"]))
    return {"xlsx": art.data, "binder": pdf, "verification": report, "binder_index": index,
            "content_hash": model.content_hash(label), "xlsx_sha256": _sha(art.data), "sources": len(art.sources)}


def _user_name(db: Session, uid) -> str | None:
    if not uid:
        return None
    u = db.get(User, uid)
    return u.name if u else None


def label_for(db: Session, wp: Workpaper, state: str) -> dict:
    m = wp.manifest or {}
    lab = {"state": state, "generated_at": m.get("generated_at"), "prepared_by": _user_name(db, wp.prepared_by)}
    if state == "approved":
        lab["approved_by"] = _user_name(db, wp.approved_by)
        lab["approved_at"] = m.get("approved_at") or (wp.approved_at.isoformat() if wp.approved_at else "")
    return lab


def _store_outputs(firm_id, wp: Workpaper, state: str, out: dict) -> dict:
    xk = object_key(firm_id, "workpapers", f"{wp.id}-v{wp.version}-{state}.xlsx")
    bk = object_key(firm_id, "workpapers", f"{wp.id}-v{wp.version}-{state}-binder.pdf")
    store().put(xk, out["xlsx"])
    store().put(bk, out["binder"])
    wp.xlsx_key, wp.binder_key = xk, bk
    return {"xlsx_key": xk, "binder_key": bk, "content_hash": out["content_hash"], "xlsx_sha256": out["xlsx_sha256"],
            "binder_sha256": _sha(out["binder"]), "verification": out["verification"],
            "binder_index": out["binder_index"], "sources": out["sources"]}


def create_workpaper(db: Session, firm_id: uuid.UUID, eng: Engagement, spec: dict, code: str, version: str,
                     template_meta: dict, actor_id: uuid.UUID | None) -> Workpaper:
    snap = inputs.load(db, eng)
    reasons = gate(snap)
    if reasons:
        audit.record(db, firm_id, actor_id, "workpaper.export_blocked", "engagement", eng.id,
                     after={"template_code": code, "reasons": reasons})
        raise ExportBlocked(reasons)
    n = (db.scalar(select(func.max(Workpaper.version)).where(Workpaper.engagement_id == eng.id,
                                                              Workpaper.template_code == code)) or 0) + 1
    wp = Workpaper(firm_id=firm_id, engagement_id=eng.id, template_code=code, template_version=version, version=n,
                   status="prepared", prepared_by=actor_id)
    db.add(wp)
    db.flush()
    snap_key = object_key(firm_id, "workpaper-inputs", f"{wp.id}.json")
    store().put(snap_key, inputs.canonical(snap).encode())
    manifest = {
        "builder": spec["builder"], "spec": spec, "template": template_meta, "engine_version": ENGINE_VERSION,
        "input_hash": inputs.snapshot_hash(snap), "snapshot_key": snap_key, "frozen": inputs.frozen_versions(snap),
        "tax_year": eng.financial_year, "tax_law": eng.tax_law,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "web_origin": get_settings().web_origin, "outputs": {},
    }
    wp.manifest = manifest
    model = build_model(spec, snap)
    out = render_outputs(model, snap, label_for(db, wp, "draft"), manifest)
    stored = _store_outputs(firm_id, wp, "draft", out)
    wp.manifest = {**manifest, "outputs": {"draft": stored}, "verification": out["verification"],
                   "summary": model.meta.get("summary"), "totals_check": totals_check(out["verification"])}
    # Metering: PLATFORM (billing) meters workpaper_export once per version on the workpaper_status_changed
    # hook fired below; a second event here would double the usage count.
    audit.record(db, firm_id, actor_id, "workpaper.generated", "workpaper", wp.id,
                 after={"template_code": code, "template_version": version, "version": n,
                        "input_hash": manifest["input_hash"], "status": wp.status,
                        "verification_ok": out["verification"]["ok"]})
    fire("workpaper_status_changed", db, wp)
    return wp


def totals_check(verification: dict) -> dict:
    """Manifest field read by the mismatched-total KPI (PLATFORM analytics): did every exported formula total
    equal the engine's paise total? Outputs are only stored when it did, so a stored workpaper says ok."""
    return {"ok": bool(verification.get("ok")), "checker": verification.get("checker"),
            "assertions_checked": verification.get("assertions_checked")}


def generate(db: Session, firm_id: uuid.UUID, engagement_id: uuid.UUID, template_code: str,
             actor_id: uuid.UUID | None, version: str | None = None) -> Workpaper:
    eng = db.get(Engagement, engagement_id)
    if eng is None or eng.firm_id != firm_id:
        raise LookupError("engagement not found")
    tpl, source = templates.resolve(db, firm_id, template_code, version)
    report = dsl.validate(tpl, known_field_keys=known_field_keys(db))
    if not report["ok"]:
        raise TemplateInvalid(report)
    data = readiness.check(db, eng, tpl)
    if not data["ready"]:
        raise NoData(data)
    meta = {"code": tpl["code"], "version": tpl["version"], "dsl_hash": templates.dsl_hash(tpl), "source": source}
    if data["empty_sections"]:
        meta["empty_sections"] = data["empty_sections"]
    return create_workpaper(db, firm_id, eng, {"builder": "dsl", "template": tpl}, tpl["code"], tpl["version"], meta,
                            actor_id)


def known_field_keys(db: Session) -> set[str]:
    from taxai.models import ExtractedField
    return set(db.scalars(select(ExtractedField.field_key).distinct()).all())


def load_snapshot(wp: Workpaper) -> dict:
    return json.loads(store().get(wp.manifest["snapshot_key"]))


# ---------------------------------------------------------------- maker-checker (F-039)

def _review(db, wp, action, actor_id, reason=None):
    db.add(WorkpaperReview(firm_id=wp.firm_id, workpaper_id=wp.id, action=action, actor_id=actor_id, reason=reason))


def _transition(db: Session, wp: Workpaper, new: str, actor_id, action: str, reason: str | None = None, **after):
    before = {"status": wp.status}
    wp.status = new
    _review(db, wp, action, actor_id, reason)
    audit.record(db, wp.firm_id, actor_id, f"workpaper.{action}", "workpaper", wp.id, before=before,
                 after={"status": new, "reason": reason, **after})
    fire("workpaper_status_changed", db, wp)


def submit(db: Session, wp: Workpaper, actor_id) -> Workpaper:
    if wp.status not in ("prepared", "rejected", "draft"):
        raise WorkflowError(409, f"cannot submit a workpaper that is {wp.status}")
    wp.submitted_at = datetime.now(timezone.utc)
    _transition(db, wp, "in_review", actor_id, "submitted")
    return wp


def _submitters(db: Session, wp: Workpaper) -> set:
    return set(db.scalars(select(WorkpaperReview.actor_id).where(WorkpaperReview.workpaper_id == wp.id,
                                                                 WorkpaperReview.action == "submitted")).all())


def _four_eyes(db: Session, firm_id) -> bool:
    f = db.get(Firm, firm_id)
    return bool(f and f.settings.get("four_eyes", True))


def approve(db: Session, wp: Workpaper, actor_id) -> Workpaper:
    if wp.status != "in_review":
        raise WorkflowError(409, f"only workpapers in review can be approved (status: {wp.status})")
    if _four_eyes(db, wp.firm_id) and (actor_id == wp.prepared_by or actor_id in _submitters(db, wp)):
        audit.record(db, wp.firm_id, actor_id, "workpaper.self_approval_blocked", "workpaper", wp.id,
                     after={"four_eyes": True})
        raise WorkflowError(403, "four-eyes is enabled: the preparer cannot approve their own workpaper")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    wp.approved_by, wp.approved_at = actor_id, now
    snap = load_snapshot(wp)
    model = build_model(wp.manifest["spec"], snap)
    manifest = {**wp.manifest, "approved_at": now.isoformat()}
    wp.manifest = manifest
    out = render_outputs(model, snap, label_for(db, wp, "approved"), manifest)
    stored = _store_outputs(wp.firm_id, wp, "approved", out)
    wp.manifest = {**manifest, "outputs": {**manifest["outputs"], "approved": stored}, "verification": out["verification"],
                   "totals_check": totals_check(out["verification"])}
    _transition(db, wp, "approved", actor_id, "approved")
    return wp


def reject(db: Session, wp: Workpaper, actor_id, reason: str) -> Workpaper:
    if wp.status != "in_review":
        raise WorkflowError(409, f"only workpapers in review can be rejected (status: {wp.status})")
    if not reason or not reason.strip():
        raise WorkflowError(422, "a reason is required to reject")
    _transition(db, wp, "rejected", actor_id, "rejected", reason=reason.strip())
    return wp


# ---------------------------------------------------------------- reproduce (F-058)

def reproduce(db: Session, wp: Workpaper, actor_id) -> dict:
    m = wp.manifest
    state = "approved" if wp.status == "approved" and "approved" in m["outputs"] else "draft"
    expected = m["outputs"][state]
    snap = load_snapshot(wp)
    snap_hash = inputs.snapshot_hash(snap)
    model = build_model(m["spec"], snap)
    out = render_outputs(model, snap, label_for(db, wp, state), m)
    live = inputs.snapshot_hash(inputs.load(db, db.get(Engagement, wp.engagement_id)))
    tpl_ok = True
    if m["builder"] == "dsl":
        tpl_ok = templates.dsl_hash(m["spec"]["template"]) == m["template"]["dsl_hash"]
    result = {
        "workpaper_id": str(wp.id), "rendition": state,
        "frozen": {"template": m["template"], "engine_version": m["engine_version"], **m["frozen"]},
        "engine_version_match": m["engine_version"] == ENGINE_VERSION,
        "template_hash_match": tpl_ok,
        "input_hash": {"expected": m["input_hash"], "actual": snap_hash, "match": snap_hash == m["input_hash"]},
        "content_hash": {"expected": expected["content_hash"], "actual": out["content_hash"],
                         "match": out["content_hash"] == expected["content_hash"]},
        "xlsx_sha256": {"expected": expected["xlsx_sha256"], "actual": out["xlsx_sha256"],
                        "match": out["xlsx_sha256"] == expected["xlsx_sha256"]},
        "verification": out["verification"],
        "live_inputs_changed_since_generation": live != m["input_hash"],
    }
    result["reproduced"] = all(result[k]["match"] for k in ("input_hash", "content_hash", "xlsx_sha256")) and tpl_ok
    audit.record(db, wp.firm_id, actor_id, "workpaper.reproduced", "workpaper", wp.id,
                 after={"reproduced": result["reproduced"], "live_changed": result["live_inputs_changed_since_generation"]})
    return result


# ---------------------------------------------------------------- exceptions CSV

def _csv_safe(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


def exceptions_csv(wp: Workpaper) -> str:
    snap = load_snapshot(wp)
    origin = wp.manifest.get("web_origin") or get_settings().web_origin
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["stable_key", "reconciliation", "kind", "severity", "status", "amount_inr", "amount_paise",
                "disposition", "reason", "resolved_by", "resolved_at", "left_txn_id", "right_txn_id",
                "left_evidence_url", "right_evidence_url", "exception_id", "run_id"])
    for x in snap["exceptions"]:
        lt, rt = x.get("left_txn_id"), x.get("right_txn_id")
        texts = [_csv_safe(v) for v in (x["stable_key"], x.get("recon_kind"), x["kind"], x["severity"], x["status"])]
        notes = [_csv_safe(v) for v in (x.get("disposition"), x.get("reason"), x.get("resolved_by"), x.get("resolved_at"))]
        w.writerow(texts + [_paise_str(x["amount_paise"]), x["amount_paise"]] + notes + [
            lt or "", rt or "", xlsx.evidence_url(origin, "transaction", lt) if lt else "",
            xlsx.evidence_url(origin, "transaction", rt) if rt else "", x["id"], x["run_id"]])
    return buf.getvalue()


def _paise_str(p: int) -> str:
    sign = "-" if p < 0 else ""
    whole, frac = divmod(abs(p), 100)
    return f"{sign}{whole}.{frac:02d}"
