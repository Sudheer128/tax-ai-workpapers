"""Deterministic money and date parsing for imports. Never floats: everything goes through Decimal.

parse_amount("1,23,456.78")      -> Amount(12345678, negative=False, dr_cr=None)
parse_amount("(2,500.00)")       -> Amount(250000, negative=True)
parse_amount("1,234.50 Dr")      -> Amount(123450, dr_cr="dr")
parse_amount("₹ 12,000 CR")      -> Amount(1200000, dr_cr="cr")
parse_amount("1.234,56", "european") -> Amount(123456)
"""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

NUMBER_FORMATS = ("indian", "international", "european")

_INDIAN = re.compile(r"^\d{1,2}(,\d{2})*,\d{3}$|^\d{1,3}$")
_INTL = re.compile(r"^\d{1,3}(,\d{3})+$|^\d+$")
_CURRENCY = re.compile(r"(₹|rs\.?|inr)", re.I)
_DRCR = re.compile(r"\b(dr|cr|debit|credit)\.?$", re.I)


class AmountError(ValueError):
    pass


@dataclass(frozen=True)
class Amount:
    paise: int  # absolute value
    negative: bool = False
    dr_cr: str | None = None  # explicit "Dr"/"Cr" suffix in the cell


def to_decimal(raw, number_format: str = "indian") -> Decimal:
    if isinstance(raw, bool):
        raise AmountError("boolean is not an amount")
    if isinstance(raw, int):
        return Decimal(raw)
    if isinstance(raw, float):  # spreadsheet numeric cell: shortest repr, never binary arithmetic
        return Decimal(repr(raw))
    if isinstance(raw, Decimal):
        return raw
    s = str(raw).strip().replace(" ", " ")
    if not s:
        raise AmountError("empty amount")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    s = _CURRENCY.sub("", s).strip()
    if s.startswith("-"):
        neg, s = (not neg), s[1:].strip()
    elif s.endswith("-"):
        neg, s = (not neg), s[:-1].strip()
    elif s.startswith("+"):
        s = s[1:].strip()
    s = s.replace(" ", "")
    if number_format == "european":
        s = s.replace(".", "\x00").replace(",", ".").replace("\x00", ",")
    if "." in s:
        whole, frac = s.split(".", 1)
    else:
        whole, frac = s, ""
    if frac and not frac.isdigit():
        raise AmountError(f"not a number: {raw!r}")
    if "," in whole:
        ok = _INDIAN.match(whole) or (number_format != "indian" and _INTL.match(whole)) \
            or (number_format == "indian" and _INTL.match(whole))  # accept 123,456 in Indian files too
        if not ok:
            raise AmountError(f"bad digit grouping: {raw!r}")
        whole = whole.replace(",", "")
    if not whole:
        whole = "0"
    if not whole.isdigit():
        raise AmountError(f"not a number: {raw!r}")
    try:
        d = Decimal(f"{whole}.{frac}" if frac else whole)
    except InvalidOperation:
        raise AmountError(f"not a number: {raw!r}")
    return -d if neg else d


def decimal_to_paise(d: Decimal) -> int:
    q = d * 100
    if q != q.to_integral_value():
        raise AmountError(f"more than 2 decimal places: {d}")
    return int(q)


def parse_amount(raw, number_format: str = "indian") -> Amount:
    """Parse one cell. Raises AmountError (never guesses)."""
    dr_cr = None
    if isinstance(raw, str):
        s = raw.strip()
        m = _DRCR.search(s)
        if m:
            dr_cr = "dr" if m.group(1).lower().startswith("d") else "cr"
            s = s[:m.start()].strip()
        raw = s
    d = to_decimal(raw, number_format)
    p = decimal_to_paise(d)
    return Amount(abs(p), p < 0, dr_cr)


def parse_paise(raw) -> int:
    """An integer paise column (our own export format)."""
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    d = to_decimal(raw, "international")
    if d != d.to_integral_value():
        raise AmountError(f"paise must be an integer: {raw!r}")
    return int(d)


def paise_to_str(p: int | None) -> str:
    """12345678 -> '123456.78' (plain, machine-readable)."""
    if p is None:
        return ""
    sign = "-" if p < 0 else ""
    p = abs(p)
    return f"{sign}{p // 100}.{p % 100:02d}"


def paise_to_decimal(p: int) -> Decimal:
    return Decimal(p) / 100


def paise_to_rupees(p: int) -> int:
    """Round half-up to whole rupees (ITR JSON amounts are whole rupees)."""
    return int((Decimal(p) / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------- dates

DEFAULT_DATE_FORMATS = ["%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%d/%m/%y",
                        "%Y-%m-%d", "%Y%m%d", "%d %B %Y"]
_EXCEL_EPOCH = date(1899, 12, 30)


class DateError(ValueError):
    pass


def parse_date(raw, formats: list[str] | None = None) -> date | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        if 1 <= raw < 100000:  # Excel serial day number
            return _EXCEL_EPOCH + timedelta(days=int(raw))
        raise DateError(f"not a date: {raw!r}")
    s = str(raw).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", s):  # ISO datetime from spreadsheet cells
        return datetime.fromisoformat(s).date()
    for fmt in formats or DEFAULT_DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise DateError(f"date {s!r} does not match {formats or 'known formats'}")
