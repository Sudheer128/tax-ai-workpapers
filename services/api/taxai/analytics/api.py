"""Analytics events (F-064), funnel and KPIs."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.orm import Session

from taxai import audit
from taxai.analytics import kpis
from taxai.analytics.events import AnalyticsRejected, clean_props, firm_opted_out, track
from taxai.db import set_context
from taxai.deps import Ctx, ctx, get_db, load_session
from taxai.models import Firm, User

router = APIRouter(tags=["analytics"])


class OperatorSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXAI_", env_file=".env", extra="ignore")
    platform_operator_emails: str = ""  # comma-separated; may see cross-firm product KPIs


def is_operator(c: Ctx) -> bool:
    allowed = {e.strip().lower() for e in OperatorSettings().platform_operator_emails.split(",") if e.strip()}
    u = c.db.get(User, c.user_id)
    return bool(u and u.email.lower() in allowed)


class EventIn(BaseModel):
    event: str = Field(max_length=60)
    props: dict = {}
    anon_id: str | None = Field(default=None, max_length=64)
    opt_out: bool = False


class ConsentIn(BaseModel):
    opt_out: bool


def _browser_opt_out(request: Request) -> bool:
    return request.headers.get("dnt") == "1" or request.headers.get("sec-gpc") == "1"


@router.post("/analytics/events", status_code=202)
def ingest_event(body: EventIn, request: Request, db: Session = Depends(get_db, scope="function")):
    """Anonymous or signed-in. Unknown events are refused; unknown or unsafe props are dropped."""
    firm_id = None
    try:
        s = load_session(db, request)
        firm_id = s.firm_id
        set_context(db, s.firm_id, s.user_id)
    except HTTPException:
        pass  # anonymous visitor
    if body.opt_out or _browser_opt_out(request) or firm_opted_out(db, firm_id):
        return {"accepted": False, "reason": "opted_out"}
    _, dropped = clean_props(body.props)
    try:
        track(db, body.event, body.props, firm_id=firm_id, anon_id=body.anon_id)
    except AnalyticsRejected as e:
        raise HTTPException(422, str(e))
    return {"accepted": True, "dropped_props": dropped}


@router.get("/analytics/consent")
def consent(c: Ctx = Depends(ctx)):
    f = c.db.get(Firm, c.firm_id)
    return {"opt_out": bool((f.settings or {}).get("analytics_opt_out"))}


@router.put("/analytics/consent")
def set_consent(body: ConsentIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    f = c.db.get(Firm, c.firm_id)
    before = bool((f.settings or {}).get("analytics_opt_out"))
    f.settings = {**(f.settings or {}), "analytics_opt_out": body.opt_out}
    audit.record(c.db, c.firm_id, c.user_id, "analytics.consent_changed", "firm", f.id,
                 before={"analytics_opt_out": before}, after={"analytics_opt_out": body.opt_out})
    return {"opt_out": body.opt_out}


@router.get("/analytics/funnel")
def get_funnel(days: int = 30, scope: str = "firm", c: Ctx = Depends(ctx)):
    c.require("read")
    days = max(1, min(days, 365))
    if scope == "product":
        if not is_operator(c):
            raise HTTPException(403, "product-wide analytics are for platform operators")
        return kpis.funnel(c.db, days)
    return kpis.funnel(c.db, days, firm_id=c.firm_id)


@router.get("/kpis")
def get_kpis(days: int = 30, c: Ctx = Depends(ctx)):
    c.require("admin")
    out = {"firm": kpis.firm_kpis(c.db),
           "not_computed": {"critical_field_precision": "needs a labelled pilot eval set (see /evals/latest)",
                            "exception_explainability": "needs SME scoring rubric"}}
    if is_operator(c):
        out["product"] = kpis.product_kpis(c.db, max(1, min(days, 365)))
    return out
