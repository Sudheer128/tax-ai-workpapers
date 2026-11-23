"""Demo / trial endpoints (F-001, F-004) and the free sample workbook (F-059)."""
import time
import uuid
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from taxai.config import get_settings
from taxai.deps import SESSION_COOKIE, Ctx, ctx, get_db
from taxai.demo import service
from taxai.demo.workbook import public_sample
from taxai.models import Firm
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["demo"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_starts: dict[str, list[float]] = defaultdict(list)  # per-process abuse throttle


class StartIn(BaseModel):
    anon_id: str | None = Field(default=None, max_length=64)
    utm_source: str | None = Field(default=None, max_length=40)
    utm_medium: str | None = Field(default=None, max_length=40)
    utm_campaign: str | None = Field(default=None, max_length=40)


def _demo_ctx(c: Ctx, engagement_id: uuid.UUID):
    f = c.db.get(Firm, c.firm_id)
    if not f.is_demo:
        raise HTTPException(403, "demo endpoints work in demo workspaces only")
    get_engagement(c, engagement_id)


@router.post("/demo/start")
def start(response: Response, request: Request, body: StartIn | None = None, db: Session = Depends(get_db, scope="function")):
    """No signup, no MFA: an anonymous synthetic workspace with a client and an engagement."""
    ip = request.client.host if request.client else "?"
    now = time.time()
    _starts[ip] = [t for t in _starts[ip] if t > now - 3600]
    if len(_starts[ip]) >= service.DemoSettings().max_starts_per_ip_hour:
        raise HTTPException(429, "too many demos started from this address; try again later")
    _starts[ip].append(now)
    body = body or StartIn()
    utm = {k: v for k, v in body.model_dump().items() if k.startswith("utm_") and v}
    out = service.start(db, body.anon_id, utm)
    response.set_cookie(SESSION_COOKIE, out["token"], httponly=True, samesite="lax",
                        secure=get_settings().env != "dev", max_age=int(service.DEMO_TTL.total_seconds()))
    return out


@router.post("/demo/{engagement_id}/run-sample")
def run_sample(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _demo_ctx(c, engagement_id)
    try:
        return service.run_sample(c, engagement_id)
    except service.DemoError as e:
        raise HTTPException(409, str(e))


@router.get("/demo/{engagement_id}")
def demo_status(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _demo_ctx(c, engagement_id)
    try:
        return service.status(c.db, service.session_for(c.db, engagement_id))
    except service.DemoError as e:
        raise HTTPException(404, str(e))


@router.get("/demo/{engagement_id}/download")
def download(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _demo_ctx(c, engagement_id)
    try:
        data, name, source = service.download(c, engagement_id)
    except service.DemoError as e:
        raise HTTPException(409, str(e))
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                                    "X-TaxAI-Source": source, "X-TaxAI-Synthetic": "true"})


@router.get("/public/sample-workbook")
def sample_workbook(db: Session = Depends(get_db, scope="function")):
    """Free sample evidenced workpaper (synthetic). No signup."""
    from taxai.analytics.events import track
    track(db, "sample_workbook_downloaded", {})
    web = get_settings().web_origin
    return Response(public_sample(web), media_type=XLSX, headers={
        "Content-Disposition": 'attachment; filename="TaxAI-sample-workpaper-SYNTHETIC.xlsx"',
        "X-TaxAI-CTA": f"{web}/demo", "Cache-Control": "public, max-age=3600"})
