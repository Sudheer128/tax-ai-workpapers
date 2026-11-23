"""Grounding checks shared by every AI feature: numbers in generated text must exist in evidence.

LLMs never compute or alter money (CONVENTIONS #3). After generation we extract every number
from the output and require it to appear in the cited evidence; unsupported sentences are
removed or the whole output is rejected, depending on the caller.
"""
import re
from decimal import Decimal, InvalidOperation

# Numbers not glued to letters: "80C", "194J", "FY2025" are references, not figures.
_NUM = re.compile(r"(?<![\w\]])\d[\d,]*(?:\.\d+)?(?!\w)")
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[(₹\"'])|\n+")
_WORD = re.compile(r"[a-z0-9]+")

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "of", "in", "on", "for", "to", "from", "by", "with",
    "and", "or", "what", "which", "who", "whom", "when", "where", "how", "much", "many", "did", "does", "do", "this",
    "that", "these", "those", "it", "its", "as", "at", "any", "there", "their", "my", "our", "your", "me", "we", "i",
    "you", "can", "could", "should", "would", "will", "please", "tell", "show", "give", "list", "about", "under",
    "has", "have", "had", "per", "if", "not", "no", "all", "us", "client", "clients", "engagement", "document",
    "documents", "find", "get", "value",
}
# Too generic to prove relevance on their own (still used for ranking).
GENERIC = {"amount", "total", "rs", "inr", "rupees", "number", "date", "year", "fy", "details", "paid", "tax"}


def to_decimal(token: str) -> Decimal | None:
    t = token.replace(",", "").rstrip(".")
    try:
        return Decimal(t).normalize()
    except InvalidOperation:
        return None


def numbers_in(text: str) -> list[tuple[str, Decimal]]:
    out = []
    for m in _NUM.finditer(text or ""):
        tok = m.group(0).rstrip(",")
        d = to_decimal(tok)
        if d is not None:
            out.append((tok, d))
    return out


def significant(d: Decimal) -> bool:
    """Single-digit integers (counts, ordinals, citation markers) are not treated as factual numbers."""
    return not (d == d.to_integral_value() and abs(d) < 10)


def number_set(*texts: str) -> set[Decimal]:
    s: set[Decimal] = set()
    for t in texts:
        s.update(d for _, d in numbers_in(t))
    return s


def unsupported_numbers(text: str, allowed: set[Decimal]) -> list[str]:
    return [tok for tok, d in numbers_in(text) if significant(d) and d not in allowed]


def sentences(text: str) -> list[str]:
    return [s for s in (p.strip() for p in _SENT.split(text or "")) if s]


def terms(text: str) -> list[str]:
    seen, out = set(), []
    for w in _WORD.findall((text or "").lower()):
        if w in STOPWORDS or len(w) < 2 or w in seen:
            continue
        seen.add(w)
        out.append(w)
    return out


def _stem(w: str) -> str:
    return w[:5] if len(w) > 5 else w


def coverage(query_terms: list[str], text: str) -> float:
    """Share of significant (non-generic) query terms present in text (prefix stemming)."""
    sig = [t for t in query_terms if t not in GENERIC] or list(query_terms)
    if not sig:
        return 0.0
    words = {_stem(w) for w in _WORD.findall((text or "").lower())}
    return sum(1 for t in sig if _stem(t) in words) / len(sig)


def term_hits(query_terms: list[str], text: str) -> int:
    words = {_stem(w) for w in _WORD.findall((text or "").lower())}
    return sum(1 for t in query_terms if _stem(t) in words)


def rupees(paise: int) -> str:
    """Indian digit grouping: 12345678 paise -> '1,23,456.78'."""
    neg = paise < 0
    paise = abs(int(paise))
    r, p = divmod(paise, 100)
    s = str(r)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return f"{'-' if neg else ''}{s}.{p:02d}"
