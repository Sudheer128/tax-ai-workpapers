"""Redacted shareable exception summary (F-060, G-06).

- A link is scoped to one engagement, expires (1 h to 30 days) and can be revoked. Only the SHA-256 of the
  token is stored; the token is shown once.
- The public view finds the firm via the narrow `share_link_lookup(h)` DB function, then reads under that
  firm's RLS context only.
- The summary contains exception kinds, severities, amounts, dates and statuses. No document names or
  content, no client name, no PAN / account numbers (redacted with the AI gateway's redactor), no AI text.
  Reviewer reasons are included only when the sharer opts in, and then redacted.
"""
import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from taxai import audit
from taxai.ai.gateway import redact
from taxai.config import get_settings
from taxai.db import set_context
from taxai.deps import Ctx, ctx, get_db
from taxai.models import Client, Engagement, Firm, ReconException, ReconRun, ShareLink, Transaction
from taxai.security import new_token, token_hash
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["sharing"])

SCOPE_TYPE = "exception_summary"


class ShareIn(BaseModel):
    engagement_id: uuid.UUID
    expires_hours: int = Field(default=72, ge=1, le=720)
    include_reasons: bool = False


def link_out(s: ShareLink) -> dict:
    now = datetime.now(timezone.utc)
    return {"id": str(s.id), "engagement_id": s.scope.get("engagement_id"), "scope": s.scope,
            "expires_at": s.expires_at.isoformat(), "revoked": s.revoked, "active": not s.revoked and s.expires_at > now,
            "created_by": str(s.created_by), "created_at": s.created_at.isoformat()}


@router.post("/share-links", status_code=201)
def create_link(body: ShareIn, c: Ctx = Depends(ctx)):
    c.require("review")  # explicit permission: reviewers / admins only
    e = get_engagement(c, body.engagement_id)
    tok = new_token()
    s = ShareLink(firm_id=c.firm_id, token_hash=token_hash(tok), created_by=c.user_id,
                  scope={"type": SCOPE_TYPE, "engagement_id": str(e.id), "include_reasons": body.include_reasons},
                  expires_at=datetime.now(timezone.utc) + timedelta(hours=body.expires_hours))
    c.db.add(s)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "share_link.created", "share_link", s.id,
                 after={"engagement_id": e.id, "expires_at": s.expires_at, "include_reasons": body.include_reasons})
    from taxai.analytics.events import track
    track(c.db, "share_link_created", {}, firm_id=c.firm_id)
    return {**link_out(s), "token": tok, "url": f"{get_settings().web_origin}/share/{tok}"}


@router.get("/share-links")
def list_links(engagement_id: uuid.UUID | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    rows = [link_out(s) for s in c.db.scalars(select(ShareLink).order_by(ShareLink.created_at.desc()))]
    return [r for r in rows if not engagement_id or r["engagement_id"] == str(engagement_id)]


@router.delete("/share-links/{link_id}")
def revoke_link(link_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("review")
    s = c.db.get(ShareLink, link_id)
    if not s:
        raise HTTPException(404, "share link not found")
    s.revoked = True
    audit.record(c.db, c.firm_id, c.user_id, "share_link.revoked", "share_link", s.id)
    return link_out(s)


def _scrub(txt: str | None, names: list[str]) -> str | None:
    if not txt:
        return None
    out, _ = redact(txt)
    for n in names:
        for part in {n, *[p for p in n.split() if len(p) >= 3]}:
            out = re.sub(re.escape(part), "[NAME]", out, flags=re.IGNORECASE)
    return out


def exception_summary(db: Session, firm_id: uuid.UUID, engagement_id: uuid.UUID, include_reasons: bool) -> dict:
    e = db.get(Engagement, engagement_id)
    if e is None:
        raise HTTPException(404, "not found")
    cl = db.get(Client, e.client_id)
    names = [cl.name] if cl and cl.name else []
    runs = {r.id: r for r in db.scalars(select(ReconRun).where(ReconRun.engagement_id == e.id))}
    excs = list(db.scalars(select(ReconException).where(ReconException.engagement_id == e.id)
                           .order_by(ReconException.severity, ReconException.amount_paise.desc())))
    txn_ids = {t for x in excs for t in (x.left_txn_id, x.right_txn_id) if t}
    dates = {t.id: t.txn_date for t in db.scalars(select(Transaction).where(Transaction.id.in_(txn_ids)))} if txn_ids else {}
    by: dict[str, dict] = {}
    rows = []
    for x in excs:
        k = by.setdefault(x.kind, {"count": 0, "amount_paise": 0, "open": 0})
        k["count"] += 1
        k["amount_paise"] += x.amount_paise
        k["open"] += x.status == "open"
        d = dates.get(x.left_txn_id) or dates.get(x.right_txn_id)
        rows.append({"ref": x.stable_key[:10], "kind": x.kind, "severity": x.severity, "amount_paise": x.amount_paise,
                     "txn_date": d.isoformat() if d else None, "status": x.status, "disposition": x.disposition,
                     "reconciliation": runs[x.run_id].kind if x.run_id in runs else None,
                     **({"reason": _scrub(x.reason, names)} if include_reasons else {})})
    return {"engagement": {"financial_year": e.financial_year, "engagement_type": e.engagement_type, "tax_law": e.tax_law},
            "totals": {"exceptions": len(excs), "open": sum(1 for x in excs if x.status == "open"),
                       "amount_paise": sum(x.amount_paise for x in excs)},
            "by_kind": by, "exceptions": rows,
            "reconciliations": [{"kind": r.kind, "rule_pack": r.rule_pack, "engine_version": r.engine_version,
                                 "created_at": r.created_at.isoformat()} for r in runs.values()]}


@router.get("/public/share/{token}")
def public_view(token: str, response: Response, db: Session = Depends(get_db, scope="function")):
    response.headers["X-Robots-Tag"] = "noindex, nofollow"  # never publicly indexable (G-06)
    h = token_hash(token)
    firm_id = db.execute(text("select firm_id from share_link_lookup(:h)"), {"h": h}).scalar()
    if not firm_id:
        raise HTTPException(404, "link not found")
    set_context(db, firm_id, None)  # this firm only from here on
    s = db.scalar(select(ShareLink).where(ShareLink.token_hash == h))
    if not s or s.revoked or s.expires_at < datetime.now(timezone.utc):
        raise HTTPException(410, "this link has expired or was revoked")
    if s.scope.get("type") != SCOPE_TYPE:
        raise HTTPException(404, "link not found")
    summary = exception_summary(db, firm_id, uuid.UUID(s.scope["engagement_id"]), bool(s.scope.get("include_reasons")))
    firm = db.get(Firm, firm_id)
    audit.record(db, firm_id, None, "share_link.viewed", "share_link", s.id)
    from taxai.analytics.events import track
    track(db, "share_link_viewed", {}, firm_id=firm_id)
    web = get_settings().web_origin
    return {"shared_by": firm.name if firm else None, "expires_at": s.expires_at.isoformat(),
            "redacted": True, "label": "Redacted exception summary. Draft working papers, not an opinion.",
            **summary,
            "cta": {"text": "Review reconciliations like this with evidence for every number.",
                    "url": f"{web}/demo?ref=share"}}
