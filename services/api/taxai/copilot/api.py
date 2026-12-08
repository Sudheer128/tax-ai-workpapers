"""Copilot endpoints (F-031, F-032, F-033, F-034, AI-06, F-043, F-035). All outputs are AI drafts."""
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from taxai import audit
from taxai.copilot import ask as ask_mod
from taxai.copilot import coding, explain, gaps, memo
from taxai.copilot.common import ai_http_errors
from taxai.copilot.models import CodingSuggestion, ReviewMemo
from taxai.db import tenant_session
from taxai.deps import Ctx, ctx
from taxai.models import ReconException, Transaction
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["copilot"])


def _staff(c: Ctx) -> None:
    c.require("read")  # client-portal users cannot use the copilot


# ---------------------------------------------------------------- F-031 ask your documents

class AskIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


@router.post("/engagements/{engagement_id}/ask")
def ask(engagement_id: uuid.UUID, body: AskIn, c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    with ai_http_errors():
        out = ask_mod.ask(c.db, c.firm_id, e.id, body.question)
    audit.record(c.db, c.firm_id, c.user_id, "ai.ask", "engagement", e.id,
                 after={"abstained": out["abstained"], "citations": len(out["citations"]),
                        "question_chars": len(body.question)})
    return out


# ---------------------------------------------------------------- F-032 exception explanations

def _exception(c: Ctx, exception_id: uuid.UUID) -> ReconException:
    x = c.db.get(ReconException, exception_id)
    if x is None:
        raise HTTPException(404, "exception not found")
    get_engagement(c, x.engagement_id)
    return x


@router.post("/exceptions/{exception_id}/explain")
def explain_exception(exception_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("write")
    x = _exception(c, exception_id)
    with ai_http_errors():
        try:
            out = explain.explain(c.db, c.firm_id, x, c.user_id)
        except explain.NumericInconsistency as err:
            # Recorded in its own transaction: the request transaction rolls back with the 422.
            with tenant_session(c.firm_id, c.user_id) as s:
                audit.record(s, c.firm_id, c.user_id, "exception.ai_explanation_rejected", "exception", x.id,
                             after={"reason": "numeric_inconsistency", "numbers": err.numbers})
            raise HTTPException(422, str(err))
        except explain.InvalidExplanation as err:
            raise HTTPException(422, str(err))
    if out.get("fallback"):
        audit.record(c.db, c.firm_id, c.user_id, "exception.ai_explanation_rejected", "exception", x.id,
                     after={"reason": out["fallback"]["reason"], "numbers": out["fallback"]["numbers"],
                            "route": out["fallback"]["rejected_route"], "replaced_by": "offline"})
    before = x.ai_explanation
    x.ai_explanation = out
    audit.record(c.db, c.firm_id, c.user_id, "exception.ai_explained", "exception", x.id,
                 before={"had_explanation": before is not None}, after={"route": out["route"], "status": "draft"})
    return out


@router.post("/exceptions/{exception_id}/explanation/approve")
def approve_explanation(exception_id: uuid.UUID, c: Ctx = Depends(ctx)):
    """AI-04 guardrail: a reviewer accepts the note. Amounts are untouched; the text stays marked AI-generated."""
    c.require("review")
    x = _exception(c, exception_id)
    if not x.ai_explanation:
        raise HTTPException(409, "no explanation to approve")
    x.ai_explanation = {**x.ai_explanation, "status": "approved", "draft": False, "ai_generated": True,
                        "approved_by": str(c.user_id), "approved_at": datetime.now(timezone.utc).isoformat()}
    audit.record(c.db, c.firm_id, c.user_id, "exception.ai_explanation_approved", "exception", x.id)
    return x.ai_explanation


# ---------------------------------------------------------------- F-033 missing evidence suggestions

@router.get("/engagements/{engagement_id}/evidence-suggestions")
def evidence_suggestions(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    with ai_http_errors():
        return gaps.evidence_suggestions(c.db, c.firm_id, e)


# ---------------------------------------------------------------- F-034 review memo

@router.post("/engagements/{engagement_id}/review-memo")
def review_memo(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    with ai_http_errors():
        try:
            return memo.draft_memo(c.db, c.firm_id, e, c.user_id)
        except memo.NothingVerified as err:
            raise HTTPException(409, str(err))


@router.get("/engagements/{engagement_id}/review-memos")
def list_memos(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    return [memo.memo_out(m) for m in c.db.scalars(select(ReviewMemo).where(ReviewMemo.engagement_id == e.id)
                                                    .order_by(ReviewMemo.created_at.desc()))]


# ---------------------------------------------------------------- AI-06 checklist advice / F-043 outreach

@router.get("/engagements/{engagement_id}/checklist-advice")
def checklist_advice(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    with ai_http_errors():
        return gaps.checklist_advice(c.db, c.firm_id, e)


class OutreachIn(BaseModel):
    item_ids: list[uuid.UUID] | None = None
    channel: str = Field(default="email", pattern="^(email|push|whatsapp|sms)$")
    recipient: str | None = Field(default=None, max_length=320)


@router.post("/engagements/{engagement_id}/outreach-draft", status_code=201)
def outreach_draft(engagement_id: uuid.UUID, body: OutreachIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    with ai_http_errors():
        try:
            return gaps.outreach_draft(c.db, c.firm_id, c.user_id, e,
                                       [str(i) for i in body.item_ids] if body.item_ids else None,
                                       body.channel, body.recipient)
        except gaps.NothingToChase as err:
            raise HTTPException(409, str(err))
        except gaps.NoRecipient as err:
            raise HTTPException(422, str(err))


# ---------------------------------------------------------------- F-035 transaction coding

class CodingIn(BaseModel):
    txn_ids: list[uuid.UUID] | None = None


@router.post("/engagements/{engagement_id}/coding-suggestions")
def coding_suggestions(engagement_id: uuid.UUID, body: CodingIn | None = None, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    with ai_http_errors():
        try:
            return coding.suggest(c.db, c.firm_id, e, c.user_id, body.txn_ids if body else None)
        except coding.NoExamples as err:
            raise HTTPException(409, str(err))


@router.get("/engagements/{engagement_id}/coding-suggestions")
def list_coding_suggestions(engagement_id: uuid.UUID, status: str | None = "pending", c: Ctx = Depends(ctx)):
    _staff(c)
    e = get_engagement(c, engagement_id)
    q = select(CodingSuggestion).where(CodingSuggestion.engagement_id == e.id)
    if status:
        q = q.where(CodingSuggestion.status == status)
    return [coding.suggestion_out(s, c.db.get(Transaction, s.txn_id))
            for s in c.db.scalars(q.order_by(CodingSuggestion.created_at))]


class ApplyItem(BaseModel):
    txn_id: uuid.UUID
    account_code: str | None = Field(default=None, max_length=60)
    accept: bool


class ApplyIn(BaseModel):
    items: list[ApplyItem] = Field(min_length=1, max_length=500)


@router.post("/coding-suggestions/apply")
def apply_coding(body: ApplyIn, c: Ctx = Depends(ctx)):
    c.require("review")

    def can_see(eid):
        try:
            get_engagement(c, eid)
            return True
        except HTTPException:
            return False
    try:
        return coding.apply(c.db, c.firm_id, c.user_id, [i.model_dump() for i in body.items], can_see)
    except LookupError as err:
        raise HTTPException(404, str(err))
    except ValueError as err:
        raise HTTPException(422, str(err))
