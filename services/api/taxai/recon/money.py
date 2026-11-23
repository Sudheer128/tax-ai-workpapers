"""Money helpers for reconciliation: integer paise only, Decimal for parsing. Never float."""
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_CURRENCY = re.compile(r"(₹|rs\.?|inr)", re.IGNORECASE)


def to_paise_int(v, field: str = "amount_paise") -> int:
    """Accept int or an integral Decimal. Floats and bools are rejected outright."""
    if isinstance(v, bool) or isinstance(v, float):
        raise TypeError(f"{field} must be integer paise, got {type(v).__name__}")
    if isinstance(v, int):
        return v
    if isinstance(v, Decimal):
        if v != v.to_integral_value():
            raise ValueError(f"{field} must be whole paise, got {v}")
        return int(v)
    raise TypeError(f"{field} must be integer paise, got {type(v).__name__}")


def parse_rupees(text: str) -> int | None:
    """Parse a rupee amount as written in Indian statements into signed paise.

    "1,23,456.78" -> 12345678; "(1,234.00)" and "-1,234" -> negative; "1,234.00 Dr" -> negative;
    "₹ 500" / "Rs. 500" / "INR 500" -> 50000. Blank -> None. Unparseable -> ValueError.
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s or s in {"-", "--"}:
        return None
    neg = False
    low = s.lower()
    if low.endswith("dr"):
        neg, s = True, s[:-2]
    elif low.endswith("cr"):
        s = s[:-2]
    s = _CURRENCY.sub("", s).strip()
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = s.replace(",", "").replace(" ", "")
    if s.startswith("-"):
        neg, s = (not neg), s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s):
        raise ValueError(f"not an amount: {text!r}")
    try:
        d = Decimal(s)
    except InvalidOperation as e:  # pragma: no cover - regex guards this
        raise ValueError(f"not an amount: {text!r}") from e
    paise = int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return -paise if neg else paise


def fmt_inr(paise: int) -> str:
    """12345678 -> '₹1,23,456.78' (Indian digit grouping)."""
    neg = paise < 0
    rupees, p = divmod(abs(int(paise)), 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"{'-' if neg else ''}₹{s}.{p:02d}"
