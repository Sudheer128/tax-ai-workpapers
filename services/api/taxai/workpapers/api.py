"""WP endpoints (API contract, WP section)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from taxai import audit
from taxai.ai.gateway import AIUnavailable
from taxai.deps import Ctx, ctx
from taxai.models import Engagement, Workpaper
from taxai.storage import store
from taxai.tenancy.service import get_engagement
from taxai.workpapers import (completeness, compose, engine, inputs, marketplace, readiness, rollforward, service,
                              templates)
from taxai.workpapers.models import RollForwardItem, WorkpaperReview, WpNote

router = APIRouter(tags=["workpapers"])

SCHEDULE_ALIASES = {"tds": "tds_schedule", "gst": "gst_2b_schedule", "gst_2b": "gst_2b_schedule",
                    "bank": "bank_tieout", "income_tax": "income_tax_summary"}


def _staff(c: Ctx, perm: str = "read") -> None:
    c.require(perm)


def _wp(c: Ctx, wp_id: uuid.UUID) -> Workpaper:
    _staff(c)
    wp = c.db.get(Workpaper, wp_id)
    if wp is None:
        raise HTTPException(404, "workpaper not found")
    get_engagement(c, wp.engagement_id)
    return wp


def wp_out(c: Ctx, wp: Workpaper) -> dict:
    m = wp.manifest or {}
    reviews = c.db.scalars(select(WorkpaperReview).where(WorkpaperReview.workpaper_id == wp.id)
                           .order_by(WorkpaperReview.at)).all()
    outputs = {k: {kk: vv for kk, vv in v.items() if not kk.endswith("_key")} for k, v in (m.get("outputs") or {}).items()}
    return {
        "id": str(wp.id), "engagement_id": str(wp.engagement_id), "template_code": wp.template_code,
        "template_version": wp.template_version, "version": wp.version, "status": wp.status,
        "label": "APPROVED" if wp.status == "approved" else "DRAFT",
        "prepared_by": str(wp.prepared_by) if wp.prepared_by else None,
        "submitted_at": wp.submitted_at.isoformat() if wp.submitted_at else None,
        "approved_by": str(wp.approved_by) if wp.approved_by else None,
        "approved_at": wp.approved_at.isoformat() if wp.approved_at else None,
        "created_at": wp.created_at.isoformat(),
        "manifest": {"builder": m.get("builder"), "template": m.get("template"), "engine_version": m.get("engine_version"),
                     "input_hash": m.get("input_hash"), "frozen": m.get("frozen"), "tax_year": m.get("tax_year"),
                     "tax_law": m.get("tax_law"), "generated_at": m.get("generated_at"), "outputs": outputs,
                     "verification": m.get("verification")},
        "summary": m.get("summary"),
        "reviews": [{"action": r.action, "actor_id": str(r.actor_id), "reason": r.reason, "at": r.at.isoformat()}
                    for r in reviews],
    }


def _blocked(e: service.ExportBlocked) -> JSONResponse:
    # Returned (not raised) so the audit record of the blocked attempt is committed.
    return JSONResponse(status_code=409, content={"detail": "export blocked: resolve these items first",
                                                  "reasons": e.reasons})


# ---------------------------------------------------------------- templates

@router.get("/templates")
def list_templates(c: Ctx = Depends(ctx)):
    _staff(c)
    return templates.catalogue(c.db, c.firm_id)


@router.get("/engagements/{engagement_id}/workpaper-templates")
def engagement_templates(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    """Templates with whether they suit this engagement type and whether its documents can fill them."""
    _staff(c)
    eng = get_engagement(c, engagement_id)
    out = []
    for t in templates.catalogue(c.db, c.firm_id):
        try:
            tpl, _ = templates.resolve(c.db, c.firm_id, t["code"], t.get("version"))
        except templates.TemplateNotFound:
            continue
        out.append({**t, **readiness.check(c.db, eng, tpl)})
    out.sort(key=lambda t: (not t["applies"], not t["ready"]))
    return out


@router.get("/templates/{code}")
def read_template(code: str, version: str | None = None, c: Ctx = Depends(ctx)):
    _staff(c)
    try:
        tpl, source = templates.resolve(c.db, c.firm_id, code, version)
    except templates.TemplateNotFound:
        raise HTTPException(404, "template not found")
    reviewed = source != "firm"
    return {**templates.summary(tpl, source, "published" if reviewed else "private", reviewed), "dsl": tpl}


class ComposeIn(BaseModel):
    description: str = Field(min_length=5, max_length=4000)
    engagement_id: uuid.UUID | None = None


@router.post("/templates/compose")
def compose_template(body: ComposeIn, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    eng = get_engagement(c, body.engagement_id) if body.engagement_id else None
    try:
        return compose.compose(c.db, c.firm_id, c.user_id, body.description, eng, service.known_field_keys(c.db))
    except AIUnavailable as e:
        raise HTTPException(503, f"AI unavailable: {e}")


# ---------------------------------------------------------------- workpapers

class GenerateIn(BaseModel):
    template_code: str
    version: str | None = None


@router.post("/engagements/{engagement_id}/workpapers", status_code=201)
def generate(engagement_id: uuid.UUID, body: GenerateIn, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    get_engagement(c, engagement_id)
    try:
        wp = service.generate(c.db, c.firm_id, engagement_id, body.template_code, c.user_id, body.version)
    except service.ExportBlocked as e:
        return _blocked(e)
    except templates.TemplateNotFound:
        raise HTTPException(404, f"template '{body.template_code}' not found")
    except service.TemplateInvalid as e:
        return JSONResponse(status_code=422, content={"detail": "template failed validation", "validation": e.report})
    except service.NoData as e:
        return JSONResponse(status_code=409, content={
            "detail": "this workpaper would be empty: upload the documents it needs first",
            "reasons": [f"Needs {m} (nothing found in this engagement)" for m in e.check["missing"]],
            "missing": e.check["missing"]})
    except service.VerificationFailed as e:
        return JSONResponse(status_code=500, content={"detail": "formula verification failed", "verification": e.report})
    return wp_out(c, wp)


@router.get("/engagements/{engagement_id}/workpapers")
def list_workpapers(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    wps = c.db.scalars(select(Workpaper).where(Workpaper.engagement_id == engagement_id)
                       .order_by(Workpaper.created_at.desc())).all()
    return [wp_out(c, w) for w in wps]


@router.get("/workpapers/{wp_id}")
def read_workpaper(wp_id: uuid.UUID, c: Ctx = Depends(ctx)):
    return wp_out(c, _wp(c, wp_id))


def _download(c: Ctx, wp: Workpaper, key: str | None, kind: str, mime: str, ext: str) -> Response:
    if not key:
        raise HTTPException(404, f"no {kind} for this workpaper")
    label = "APPROVED" if wp.status == "approved" else "DRAFT"
    audit.record(c.db, c.firm_id, c.user_id, f"workpaper.{kind}_downloaded", "workpaper", wp.id, after={"label": label})
    name = f"{wp.template_code}-v{wp.version}-{label}.{ext}"
    return Response(store().get(key), media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/workpapers/{wp_id}/xlsx")
def download_xlsx(wp_id: uuid.UUID, c: Ctx = Depends(ctx)):
    wp = _wp(c, wp_id)
    return _download(c, wp, wp.xlsx_key, "xlsx",
                     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx")


@router.get("/workpapers/{wp_id}/binder")
def download_binder(wp_id: uuid.UUID, c: Ctx = Depends(ctx)):
    wp = _wp(c, wp_id)
    return _download(c, wp, wp.binder_key, "binder", "application/pdf", "pdf")


@router.get("/workpapers/{wp_id}/exceptions.csv")
def download_exceptions(wp_id: uuid.UUID, c: Ctx = Depends(ctx)):
    wp = _wp(c, wp_id)
    audit.record(c.db, c.firm_id, c.user_id, "workpaper.exceptions_downloaded", "workpaper", wp.id)
    return Response(service.exceptions_csv(wp), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{wp.template_code}-v{wp.version}-exceptions.csv"'})


class RejectIn(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


def _flow(c: Ctx, fn, *args):
    try:
        return fn(*args)
    except service.WorkflowError as e:
        raise HTTPException(e.status, e.message)


@router.post("/workpapers/{wp_id}/submit")
def submit(wp_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    wp = _wp(c, wp_id)
    return wp_out(c, _flow(c, service.submit, c.db, wp, c.user_id))


@router.post("/workpapers/{wp_id}/approve")
def approve(wp_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c, "approve")
    wp = _wp(c, wp_id)
    try:
        return wp_out(c, service.approve(c.db, wp, c.user_id))
    except service.WorkflowError as e:
        # Commit the audit of a blocked self-approval, then refuse.
        return JSONResponse(status_code=e.status, content={"detail": e.message})


@router.post("/workpapers/{wp_id}/reject")
def reject(wp_id: uuid.UUID, body: RejectIn, c: Ctx = Depends(ctx)):
    _staff(c, "approve")
    wp = _wp(c, wp_id)
    return wp_out(c, _flow(c, service.reject, c.db, wp, c.user_id, body.reason))


@router.post("/workpapers/{wp_id}/reproduce")
def reproduce(wp_id: uuid.UUID, c: Ctx = Depends(ctx)):
    wp = _wp(c, wp_id)
    return service.reproduce(c.db, wp, c.user_id)


# ---------------------------------------------------------------- completeness, schedules

@router.get("/engagements/{engagement_id}/completeness")
def engagement_completeness(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    eng = get_engagement(c, engagement_id)
    return completeness.score(inputs.load(c.db, eng))


@router.get("/engagements/{engagement_id}/schedules/{code}")
def schedule(engagement_id: uuid.UUID, code: str, c: Ctx = Depends(ctx)):
    _staff(c)
    eng = get_engagement(c, engagement_id)
    tcode = SCHEDULE_ALIASES.get(code, code)
    try:
        tpl, source = templates.resolve(c.db, c.firm_id, tcode)
    except templates.TemplateNotFound:
        raise HTTPException(404, f"schedule '{code}' not found")
    snap = inputs.load(c.db, eng)
    model = engine.build(tpl, snap)
    view = engine.model_summary(model)
    return {"code": code, "template_code": tpl["code"], "template_version": tpl["version"], "source": source,
            "tax_year": eng.financial_year, "tax_law": eng.tax_law, "tax_year_label": model.meta["tax_year_label"],
            "regulation": model.meta["regulation"], "rule_packs": model.meta["rule_packs"],
            "input_hash": inputs.snapshot_hash(snap), "sheets": view["sheets"], "draft": True}


# ---------------------------------------------------------------- roll-forward & notes

class RollIn(BaseModel):
    from_engagement_id: uuid.UUID


@router.post("/engagements/{engagement_id}/roll-forward")
def roll_forward(engagement_id: uuid.UUID, body: RollIn, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    eng = get_engagement(c, engagement_id)
    prior = get_engagement(c, body.from_engagement_id)
    try:
        return rollforward.roll_forward(c.db, c.firm_id, eng, prior, c.user_id)
    except rollforward.RollForwardError as e:
        raise HTTPException(e.status, e.message)


@router.get("/engagements/{engagement_id}/roll-forward")
def roll_forward_items(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return rollforward.listing(c.db, engagement_id)


@router.post("/roll-forward/{item_id}/verify")
def verify_roll_item(item_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    it = c.db.get(RollForwardItem, item_id)
    if it is None:
        raise HTTPException(404, "item not found")
    get_engagement(c, it.engagement_id)
    try:
        return rollforward.item_out(rollforward.verify_item(c.db, c.firm_id, it, c.user_id))
    except rollforward.RollForwardError as e:
        raise HTTPException(e.status, e.message)


class NoteIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=20000)


@router.get("/engagements/{engagement_id}/workpaper-notes")
def list_notes(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    get_engagement(c, engagement_id)
    return rollforward.listing(c.db, engagement_id)["notes"]


@router.post("/engagements/{engagement_id}/workpaper-notes", status_code=201)
def add_note(engagement_id: uuid.UUID, body: NoteIn, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    get_engagement(c, engagement_id)
    n = WpNote(firm_id=c.firm_id, engagement_id=engagement_id, title=body.title, body=body.body, created_by=c.user_id)
    c.db.add(n)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "note.created", "wp_note", n.id, after={"title": body.title})
    return rollforward.note_out(n)


@router.post("/workpaper-notes/{note_id}/verify")
def verify_note(note_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    n = c.db.get(WpNote, note_id)
    if n is None:
        raise HTTPException(404, "note not found")
    get_engagement(c, n.engagement_id)
    try:
        return rollforward.note_out(rollforward.verify_note(c.db, c.firm_id, n, c.user_id))
    except rollforward.RollForwardError as e:
        raise HTTPException(e.status, e.message)


# ---------------------------------------------------------------- consolidation

class PairIn(BaseModel):
    left_txn_id: uuid.UUID
    right_txn_id: uuid.UUID
    note: str | None = Field(default=None, max_length=300)


class ConsolidationIn(BaseModel):
    entity_ids: list[uuid.UUID] | None = None
    source_kind: str = "ledger"
    intercompany: list[PairIn] = []
    auto_match: bool = True
    date_window_days: int = Field(default=7, ge=0, le=366)


@router.post("/engagements/{engagement_id}/consolidation", status_code=201)
def consolidation(engagement_id: uuid.UUID, body: ConsolidationIn, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    eng: Engagement = get_engagement(c, engagement_id)
    from taxai.workpapers.consolidation import CODE, VERSION
    from taxai.workpapers.model import ModelError
    params = body.model_dump(mode="json")
    if params["entity_ids"] is None:
        params.pop("entity_ids")
    try:
        wp = service.create_workpaper(c.db, c.firm_id, eng, {"builder": "consolidation", "params": params}, CODE, VERSION,
                                      {"code": CODE, "version": VERSION, "dsl_hash": None, "source": "builtin"},
                                      c.user_id)
    except service.ExportBlocked as e:
        return _blocked(e)
    except ModelError as e:
        raise HTTPException(422, str(e))
    return wp_out(c, wp)


# ---------------------------------------------------------------- marketplace

class SubmitIn(BaseModel):
    dsl: dict
    visibility: str = "public"
    origin: str = Field(default="manual", pattern="^(manual|ai_draft)$")


def _mk(fn, *args):
    try:
        return fn(*args)
    except marketplace.MarketplaceError as e:
        content = {"detail": e.message}
        if e.report:
            content["validation"] = e.report
        return JSONResponse(status_code=e.status, content=content)


@router.post("/marketplace/templates", status_code=201)
def submit_template(body: SubmitIn, c: Ctx = Depends(ctx)):
    _staff(c, "write")
    return _mk(marketplace.submit, c.db, c.firm_id, c.user_id, body.dsl, body.visibility, body.origin,
               service.known_field_keys(c.db))


@router.get("/marketplace/templates")
def list_marketplace(c: Ctx = Depends(ctx)):
    _staff(c)
    return marketplace.listing(c.db, c.firm_id)


class ReviewIn(BaseModel):
    decision: str
    notes: str | None = Field(default=None, max_length=2000)


@router.post("/marketplace/templates/{template_id}/review")
def review_template(template_id: uuid.UUID, body: ReviewIn, c: Ctx = Depends(ctx)):
    _staff(c)
    return _mk(marketplace.review, c.db, c.firm_id, c.user_id, c.can("approve"), template_id, body.decision, body.notes)
