"""Indian number and date parsing. Money is always integer paise via Decimal (never float)."""
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_CUR = re.compile(r"(?i)(₹|rs\.?|inr)")
_AMOUNT_RE = re.compile(
    r"^\(?[-+]?\(?\s*(?:\d{1,3}(?:,\d{2,3})*|\d+)(?:\.\d{1,4})?\s*\)?\s*(?:cr\.?|dr\.?|-)?$", re.I)
# Amount-looking token in a PDF word: digits with optional Indian/intl grouping and exactly 2 decimals.
AMOUNT_TOKEN = re.compile(r"^\(?-?(?:\d{1,3}(?:,\d{2,3})+|\d+)\.\d{2}\)?(?:Cr|Dr|CR|DR)?$")


class AmountError(ValueError):
    pass


def parse_amount(raw, *, allow_blank: bool = True) -> tuple[int | None, str | None]:
    """Parse "1,23,456.78", "(1,234.00)", "1,234.00 Dr", "₹ 500", Decimal/int/float(from xlsx) to (paise, drcr).

    drcr is "dr"/"cr" when the text carries a suffix, else None. Brackets or a leading minus give a
    negative value. Blank / "-" -> (None, None).
    """
    if raw is None:
        return None, None
    if isinstance(raw, bool):
        raise AmountError(f"not an amount: {raw!r}")
    if isinstance(raw, (int, Decimal)):
        return to_paise(Decimal(raw)), None
    if isinstance(raw, float):  # values read from xlsx cells: shortest repr is exact for 2dp money
        return to_paise(Decimal(repr(raw))), None
    s = str(raw).strip().replace("\xa0", " ")
    s = _CUR.sub("", s).strip()
    if s in ("", "-", "--", "—", "nil", "Nil", "NIL"):
        if allow_blank:
            return None, None
        raise AmountError("blank amount")
    drcr = None
    m = re.search(r"(?i)\s*(cr|dr)\.?$", s)
    if m:
        drcr = m.group(1).lower()
        s = s[:m.start()].strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    if s.endswith("-") and not s.startswith("-"):  # trailing minus (some bank exports)
        neg, s = True, s[:-1].strip()
    if s.startswith("-"):
        neg, s = not neg, s[1:].strip()
    elif s.startswith("+"):
        s = s[1:].strip()
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{2,3})*|\d+)(?:\.\d+)?", s):
        raise AmountError(f"not an amount: {raw!r}")
    try:
        v = Decimal(s.replace(",", ""))
    except InvalidOperation:
        raise AmountError(f"not an amount: {raw!r}")
    p = to_paise(v)
    return (-p if neg else p), drcr


def to_paise(v: Decimal) -> int:
    return int((v * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def amount_or_none(raw) -> int | None:
    try:
        return parse_amount(raw)[0]
    except AmountError:
        return None


def is_amount_token(s: str) -> bool:
    return bool(AMOUNT_TOKEN.match(s.strip()))


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_MONTHS.update({"sept": 9, "june": 6, "july": 7, "march": 3, "april": 4, "january": 1, "february": 2,
                "august": 8, "september": 9, "october": 10, "november": 11, "december": 12})
_D_NUM = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2}|\d{4})$")
_D_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ].*)?$")
_D_MON = re.compile(r"^(\d{1,2})[\s\-/.]?([A-Za-z]{3,9})[\s\-/.,]*(\d{2}|\d{4})$")


def parse_date(raw) -> date | None:
    """Indian day-first dates: 01/04/2025, 01-04-25, 01.04.2025, 01-Apr-2025, 01 Apr 25, 2025-04-01 (ISO)."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw).strip().replace("\xa0", " ")
    if not s:
        return None
    try:
        if m := _D_ISO.match(s):
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if m := _D_NUM.match(s):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return date(_year(y), mo, d)
        if m := _D_MON.match(s):
            mo = _MONTHS.get(m.group(2).lower()) or _MONTHS.get(m.group(2).lower()[:3])
            if mo:
                return date(_year(int(m.group(3))), mo, int(m.group(1)))
    except ValueError:
        return None
    return None


def _year(y: int) -> int:
    return y if y > 99 else 2000 + y


def is_date_token(s: str) -> bool:
    return parse_date(s) is not None


def fy_bounds(fy: str) -> tuple[date, date]:
    """'2025-26' -> (2025-04-01, 2026-03-31)."""
    start = int(fy[:4])
    return date(start, 4, 1), date(start + 1, 3, 31)


def fy_of(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def ay_to_fy(ay: str) -> str:
    """Assessment year '2026-27' -> financial year '2025-26'."""
    start = int(ay[:4]) - 1
    return f"{start}-{(start + 1) % 100:02d}"


def fy_to_ay(fy: str) -> str:
    start = int(fy[:4]) + 1
    return f"{start}-{(start + 1) % 100:02d}"


def norm_year(s: str) -> str | None:
    """'2026-27', '2026-2027', '2026–27' -> '2026-27'."""
    m = re.search(r"(20\d{2})\s*[-–/]\s*(\d{2,4})", s or "")
    if not m:
        return None
    a, b = int(m.group(1)), int(m.group(2)[-2:])
    return f"{a}-{b:02d}" if (a + 1) % 100 == b else None
