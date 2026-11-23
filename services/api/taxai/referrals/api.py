"""Referral / partner codes, invite links and attribution (F-065)."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.billing.models import CreditGrant
from taxai.config import get_settings
from taxai.db import set_context
from taxai.deps import Ctx, ctx, get_db
from taxai.models import Firm, utcnow
from taxai.referrals import service
from taxai.referrals.models import ReferralAttribution, ReferralCode

router = APIRouter(tags=["referrals"])

NEW_FIRM_WINDOW = timedelta(days=30)


class CodeIn(BaseModel):
    kind: str = "firm"
    label: str | None = Field(default=None, max_length=120)


def _invite_url(code: str) -> str:
    return f"{get_settings().web_origin}/r/{code}"


def code_out(db: Session, rc: ReferralCode) -> dict:
    stats = dict(db.execute(select(ReferralAttribution.event, func.count()).where(ReferralAttribution.code_id == rc.id)
                            .group_by(ReferralAttribution.event)).all())
    attr_ids = [str(a) for (a,) in db.execute(select(ReferralAttribution.id).where(ReferralAttribution.code_id == rc.id))]
    rewards = db.scalar(select(func.coalesce(func.sum(CreditGrant.credits), 0)).where(
        CreditGrant.source == "referral", CreditGrant.source_ref.in_(attr_ids))) if attr_ids else 0
    return {"id": str(rc.id), "code": rc.code, "kind": rc.kind, "label": rc.label, "active": rc.active,
            "invite_url": _invite_url(rc.code), "clicks": stats.get("click", 0), "signups": stats.get("signup", 0),
            "reward_credits": int(rewards or 0), "created_at": rc.created_at.isoformat()}


@router.post("/referrals", status_code=201)
def create_code(body: CodeIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    if body.kind not in ("firm", "partner"):
        raise HTTPException(422, "kind must be firm or partner")
    if c.db.get(Firm, c.firm_id).is_demo:
        raise HTTPException(403, "demo workspaces cannot create referral codes")
    rc = ReferralCode(firm_id=c.firm_id, code=service.new_code(c.firm_id), kind=body.kind, label=body.label,
                      created_by=c.user_id)
    c.db.add(rc)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "referral.code_created", "referral_code", rc.id, after={"kind": rc.kind})
    return code_out(c.db, rc)


@router.get("/referrals")
def list_codes(c: Ctx = Depends(ctx)):
    c.require("admin")
    return [code_out(c.db, rc) for rc in c.db.scalars(select(ReferralCode).order_by(ReferralCode.created_at))]


def _load(db: Session, code: str) -> ReferralCode | None:
    fid = service.firm_of(code)
    if not fid:
        return None
    set_context(db, fid, None)
    rc = db.scalar(select(ReferralCode).where(ReferralCode.code == code))
    return rc if rc and rc.active and rc.firm_id == fid else None


@router.get("/referrals/{code}")
def open_code(code: str, anon_id: str | None = None, db: Session = Depends(get_db, scope="function")):
    """Public: landing for an invite link. Records a click; reveals only the referrer's display name."""
    rc = _load(db, code)
    if not rc:
        raise HTTPException(404, "invite link not valid")
    db.add(ReferralAttribution(firm_id=rc.firm_id, code_id=rc.id, event="click",
                               anon_id=anon_id if anon_id and len(anon_id) <= 64 else None))
    db.flush()
    firm = db.get(Firm, rc.firm_id)
    from taxai.analytics.events import track
    track(db, "referral_clicked", {"kind": rc.kind}, anon_id=anon_id)
    web = get_settings().web_origin
    return {"valid": True, "kind": rc.kind, "referred_by": (firm.theme or {}).get("display_name") or firm.name,
            "invite_url": _invite_url(rc.code),
            "cta": {"text": "Try the 3-step demo on synthetic documents, then sign up.",
                    "demo_url": f"{web}/demo?ref={rc.code}", "signup_url": f"{web}/signup?ref={rc.code}"}}


@router.post("/referrals/{code}/redeem")
def redeem(code: str, c: Ctx = Depends(ctx)):
    """Called by a newly signed-up firm's admin. Attribution is written to the referrer's tenant."""
    c.require("admin")
    me = c.db.get(Firm, c.firm_id)
    if me.is_demo:
        raise HTTPException(403, "demo workspaces cannot redeem referral codes")
    if (me.settings or {}).get("referred_by"):
        raise HTTPException(409, "this firm already used a referral code")
    if utcnow() - me.created_at > NEW_FIRM_WINDOW:
        raise HTTPException(409, "referral codes apply to new firms only")
    my_firm, my_user = c.firm_id, c.user_id
    rc = _load(c.db, code)  # switches to the referrer's tenant context
    try:
        if not rc:
            raise HTTPException(404, "invite link not valid")
        if rc.firm_id == my_firm:
            raise HTTPException(409, "a firm cannot refer itself")
        att = ReferralAttribution(firm_id=rc.firm_id, code_id=rc.id, event="signup", referred_firm_id=my_firm)
        c.db.add(att)
        c.db.flush()
        credits = service.apply_reward(c.db, att)
        audit.record(c.db, rc.firm_id, None, "referral.signup_attributed", "referral_code", rc.id,
                     after={"reward_credits": credits})
        c.db.flush()
        kind = rc.kind
    finally:
        set_context(c.db, my_firm, my_user)  # back to the caller's own tenant
    me = c.db.get(Firm, my_firm)
    me.settings = {**(me.settings or {}), "referred_by": {"kind": kind, "at": utcnow().isoformat()}}
    audit.record(c.db, my_firm, my_user, "referral.redeemed", "firm", my_firm, after={"kind": kind})
    from taxai.analytics.events import track
    track(c.db, "referral_redeemed", {"kind": kind}, firm_id=my_firm)
    return {"ok": True, "kind": kind}
