"""Deterministic Indian individual income-tax calculator (F-037). Integer paise throughout.

Scope (draft, SME approval required - R-01): resident or non-resident individuals, FY 2024-25 and
FY 2025-26, old vs new regime, normal-rate income only (salary, house property >= 0, business,
other sources). Steps:
  1. Standard deduction on salary: min(salary, SD of the regime).
  2. Gross total income = salary after SD + house property + business + other sources.
  3. Chapter VI-A deductions (old regime only), each capped.
  4. Total income rounded to the nearest Rs 10 (s.288A: paise ignored, last digit >= 5 rounds up).
  5. Slab tax.
  6. Rebate u/s 87A (resident only); new regime has marginal relief above the threshold.
  7. Surcharge by income threshold, with marginal relief at each threshold.
  8. Health & Education Cess on (tax + surcharge).
  9. Tax payable rounded to the nearest Rs 10 (s.288B).
"""
import json
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

RATES_FILE = Path(__file__).parent / "rates" / "IN-individual.json"
INCOME_KEYS = ("salary", "house_property", "business", "other_sources")
AGES = ("below_60", "60_to_80", "80_plus")
REGIMES = ("old", "new")


class TaxCalcError(ValueError):
    pass


@lru_cache
def rates() -> dict:
    return json.loads(RATES_FILE.read_text(encoding="utf-8"))


def supported_years() -> list[str]:
    return sorted(rates()["years"])


def _p(rupees: int) -> int:
    return int(rupees) * 100


def _pct(amount_paise: int, pct) -> int:
    return int((Decimal(amount_paise) * Decimal(str(pct)) / Decimal(100)).quantize(Decimal(1), ROUND_HALF_UP))


def round_to_ten_rupees(paise: int) -> int:
    """s.288A / s.288B: ignore paise; last rupee digit >= 5 rounds up to the next multiple of ten."""
    r = max(0, paise) // 100
    last = r % 10
    r = r - last + (10 if last >= 5 else 0)
    return r * 100


def slab_tax(income_paise: int, slabs: list) -> int:
    tax, lower = 0, 0
    for upper, rate in slabs:
        top = income_paise if upper is None else min(income_paise, _p(upper))
        if top > lower:
            tax += _pct(top - lower, rate)
        if upper is None or income_paise <= _p(upper):
            break
        lower = _p(upper)
    return tax


@dataclass
class TaxResult:
    tax_year: str
    regime: str
    age_category: str
    resident: bool
    income_paise: dict
    standard_deduction_paise: int
    gross_total_income_paise: int
    deductions_allowed_paise: dict
    deductions_ignored: dict
    total_deductions_paise: int
    taxable_income_paise: int
    slab_tax_paise: int
    rebate_87a_paise: int
    tax_after_rebate_paise: int
    surcharge_paise: int
    surcharge_marginal_relief_paise: int
    cess_paise: int
    total_tax_paise: int
    rates_code: str
    rates_version: str
    rates_status: str
    steps: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


LIMITATIONS = [
    "Draft rates - not approved by a tax SME (R-01). Not filing advice.",
    "Normal-rate income only: capital gains, lottery/special-rate income, agricultural income and clubbing are not "
    "modelled; surcharge caps on special-rate income are not applied.",
    "House property must be zero or positive (loss set-off rules differ by regime and are not modelled).",
    "Old-regime deductions modelled: 80C, 80CCD(1B), 80D (self/family, capped by age), 80TTA. HRA, LTA, 80CCD(2), "
    "80G, 80E and others are not modelled.",
    "Rebate u/s 87A is applied to resident individuals only, on total income as computed here.",
    "Alternative minimum tax, interest u/s 234A/B/C, advance tax and TDS credits are out of scope.",
]


def _rupees(paise: int) -> str:
    from taxai.ai.grounding import rupees
    return rupees(paise)


def compute(tax_year: str, regime: str, income: dict[str, int], deductions: dict[str, int] | None = None, *,
            age_category: str = "below_60", resident: bool = True) -> TaxResult:
    all_rates = rates()
    if tax_year not in all_rates["years"]:
        raise TaxCalcError(f"tax year {tax_year} not supported (supported: {supported_years()})")
    if regime not in REGIMES:
        raise TaxCalcError("regime must be 'old' or 'new'")
    if age_category not in AGES:
        raise TaxCalcError(f"age_category must be one of {AGES}")
    unknown = set(income) - set(INCOME_KEYS)
    if unknown:
        raise TaxCalcError(f"unsupported income heads {sorted(unknown)} (supported: {INCOME_KEYS})")
    inc = {k: int(income.get(k, 0) or 0) for k in INCOME_KEYS}
    for k, v in inc.items():
        if v < 0:
            raise TaxCalcError(f"{k} must not be negative")
    year = all_rates["years"][tax_year]
    r = year[regime]
    steps: list[str] = []

    sd = min(inc["salary"], _p(r["standard_deduction"]))
    steps.append(f"Standard deduction = min(salary {_rupees(inc['salary'])}, {_rupees(_p(r['standard_deduction']))}) "
                 f"= {_rupees(sd)}")
    gti = inc["salary"] - sd + inc["house_property"] + inc["business"] + inc["other_sources"]
    steps.append(f"Gross total income = salary - standard deduction + house property + business + other sources "
                 f"= {_rupees(gti)}")

    allowed, ignored = {}, {}
    for k, v in (deductions or {}).items():
        v = int(v or 0)
        rule = r["deductions"].get(k)
        if v <= 0:
            continue
        if rule is None:
            ignored[k] = "not allowed under the new regime" if regime == "new" else "not modelled"
            continue
        if "ages" in rule and age_category not in rule["ages"]:
            ignored[k] = f"not available for age category {age_category}"
            continue
        cap = _p(rule["cap_by_age"][age_category]) if "cap_by_age" in rule else _p(rule["cap"])
        allowed[k] = min(v, cap)
        steps.append(f"Deduction {k} = min(claimed {_rupees(v)}, cap {_rupees(cap)}) = {_rupees(allowed[k])}")
    total_ded = min(sum(allowed.values()), gti)
    taxable = round_to_ten_rupees(gti - total_ded)
    steps.append(f"Total income = {_rupees(gti)} - deductions {_rupees(total_ded)}, rounded to nearest Rs 10 "
                 f"(s.288A) = {_rupees(taxable)}")

    slabs = r["slabs"].get("all") or r["slabs"][age_category]
    base = slab_tax(taxable, slabs)
    steps.append(f"Slab tax on {_rupees(taxable)} = {_rupees(base)}")

    rebate = 0
    reb = r["rebate_87a"]
    if resident:
        if taxable <= _p(reb["max_income"]):
            rebate = min(base, _p(reb["max_rebate"]))
        elif reb["marginal_relief"] and base > taxable - _p(reb["max_income"]):
            rebate = base - (taxable - _p(reb["max_income"]))
            steps.append(f"87A marginal relief: tax limited to income above {_rupees(_p(reb['max_income']))}")
    after_rebate = base - rebate
    steps.append(f"Rebate u/s 87A = {_rupees(rebate)}; tax after rebate = {_rupees(after_rebate)}")

    surcharge, relief = 0, 0
    bands = r["surcharge"]
    for i in range(len(bands) - 1, -1, -1):
        threshold, rate = _p(bands[i][0]), bands[i][1]
        if taxable > threshold:
            full = _pct(after_rebate, rate)
            prev_rate = bands[i - 1][1] if i > 0 else 0
            at_threshold = slab_tax(threshold, slabs)
            cap = at_threshold + _pct(at_threshold, prev_rate) + (taxable - threshold)
            surcharge = max(0, min(full, cap - after_rebate))
            relief = full - surcharge
            steps.append(f"Surcharge {rate}% (income above {_rupees(threshold)}) = {_rupees(full)}"
                         + (f"; marginal relief {_rupees(relief)} -> surcharge {_rupees(surcharge)}" if relief else ""))
            break
    cess = _pct(after_rebate + surcharge, year["cess_percent"])
    steps.append(f"Health & Education Cess {year['cess_percent']}% of {_rupees(after_rebate + surcharge)} = {_rupees(cess)}")
    total = round_to_ten_rupees(after_rebate + surcharge + cess)
    steps.append(f"Tax payable rounded to nearest Rs 10 (s.288B) = {_rupees(total)}")

    assumptions = [f"Tax year {tax_year} ({year['law']}), {regime} regime, age {age_category.replace('_', ' ')}, "
                   f"{'resident' if resident else 'non-resident'} individual."]
    return TaxResult(tax_year=tax_year, regime=regime, age_category=age_category, resident=resident, income_paise=inc,
                     standard_deduction_paise=sd, gross_total_income_paise=gti, deductions_allowed_paise=allowed,
                     deductions_ignored=ignored, total_deductions_paise=total_ded, taxable_income_paise=taxable,
                     slab_tax_paise=base, rebate_87a_paise=rebate, tax_after_rebate_paise=after_rebate,
                     surcharge_paise=surcharge, surcharge_marginal_relief_paise=relief, cess_paise=cess,
                     total_tax_paise=total, rates_code=all_rates["code"], rates_version=all_rates["version"],
                     rates_status=all_rates["status"], steps=steps, assumptions=assumptions,
                     limitations=list(LIMITATIONS))
