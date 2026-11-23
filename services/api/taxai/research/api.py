"""Law/rule research endpoints (F-036, AI-11)."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from taxai import audit
from taxai.copilot.common import ai_http_errors
from taxai.deps import Ctx, ctx
from taxai.research import service

router = APIRouter(tags=["research"])


class ResearchIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    tax_year: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")


@router.post("/research/ask")
def research_ask(body: ResearchIn, c: Ctx = Depends(ctx)):
    c.require("read")
    with ai_http_errors():
        try:
            out = service.ask(c.db, c.firm_id, body.question, body.tax_year)
        except ValueError as e:
            raise HTTPException(422, str(e))
    audit.record(c.db, c.firm_id, c.user_id, "ai.research", "research", None,
                 after={"tax_year": out["tax_year"], "abstained": out["abstained"], "citations": len(out["citations"])})
    return out


@router.get("/research/sources")
def research_sources(tax_year: str | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    try:
        return service.sources(tax_year)
    except ValueError as e:
        raise HTTPException(422, str(e))
