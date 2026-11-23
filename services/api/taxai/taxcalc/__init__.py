"""Deterministic tax computation package (F-037). Public API: `compute(...) -> TaxResult`."""
from taxai.taxcalc.engine import TaxCalcError, TaxResult, compute, rates, round_to_ten_rupees, supported_years

__all__ = ["TaxCalcError", "TaxResult", "compute", "rates", "round_to_ten_rupees", "supported_years"]
