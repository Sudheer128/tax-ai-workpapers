"""Tax planning scenarios endpoint (F-037)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from taxai import audit
from taxai.deps import Ctx, ctx
from taxai.taxcalc.engine import TaxCalcError, rates, supported_years
from taxai.taxcalc.scenarios import run
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["taxcalc"])


class Assumptions(BaseModel):
    tax_year: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    age_category: str = Field(default="below_60", pattern="^(below_60|60_to_80|80_plus)$")
    resident: bool = True
    income: dict[str, int] = Field(default_factory=dict)  # paise, e.g. {"salary": 150000000}
    deductions: dict[str, int] = Field(default_factory=dict)  # paise, e.g. {"80C": 15000000}


class ScenarioIn(BaseModel):
    assumptions: Assumptions = Field(default_factory=Assumptions)


@router.post("/engagements/{engagement_id}/scenarios")
def scenarios(engagement_id: uuid.UUID, body: ScenarioIn, c: Ctx = Depends(ctx)):
    c.require("read")
    e = get_engagement(c, engagement_id)
    try:
        out = run(c.db, c.firm_id, e, body.assumptions.model_dump())
    except (TaxCalcError, ValueError) as err:
        raise HTTPException(422, str(err))
    audit.record(c.db, c.firm_id, c.user_id, "taxcalc.scenario_run", "engagement", e.id,
                 after={"tax_year": out["tax_year"], "rates_version": out["rates"]["version"],
                        "lower_regime": out["lower_regime"]})
    return out


@router.get("/taxcalc/rates")
def taxcalc_rates(c: Ctx = Depends(ctx)):
    c.require("read")
    r = rates()
    return {"code": r["code"], "version": r["version"], "status": r["status"], "supported_years": supported_years(),
            "years": r["years"]}
