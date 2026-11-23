"""Shared parser plumbing: detection scoring, tabular row iteration, standard cross-checks."""
import re

from taxai.parsers.base import CONF_WEAK, FieldOut, ParseResult, TxnOut
from taxai.parsers.layout import Row
from taxai.parsers.money import AmountError, parse_amount, parse_date
from taxai.parsers.source import Source
from taxai.parsers.tabular import Sheet, find_header

TAN_RE = re.compile(r"\b([A-Z]{4}\d{5}[A-Z])\b")
PAN_RE = re.compile(r"\b([A-Z]{5}\d{4}[A-Z])\b")
GSTIN_RE = re.compile(r"\b(\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b")
AMT = r"(\(?-?[\d,]+\.\d{2}\)?(?:\s*(?:Cr|Dr|CR|DR))?)"


class Parser:
    doc_type = "other"
    source_kind: str | None = None
    keywords: list[tuple[str, float]] = []  # (regex, weight)
    expected: dict[str, bool] = {}  # field_key -> critical
    formats: tuple[str, ...] = ("pdf", "image", "csv", "xlsx", "json", "txt")  # Source.kind values handled

    def detect(self, src: Source) -> float:
        if src.kind not in self.formats:
            return 0.0
        return kw_score(src.text, self.keywords)

    def parse(self, src: Source) -> ParseResult:  # pragma: no cover - abstract
        raise NotImplementedError

    def result(self) -> ParseResult:
        return ParseResult(doc_type=self.doc_type, parser=type(self).__name__)

    def finalize(self, res: ParseResult, expected: dict[str, bool] | None = None) -> ParseResult:
        """Mark critical fields and record missing expected ones."""
        expected = self.expected if expected is None else expected
        for f in res.fields:
            if expected.get(f.field_key):
                f.critical = True
        have = {f.field_key for f in res.fields}
        missing = [k for k, crit in expected.items() if crit and k not in have]
        if missing:
            res.warn("missing_fields", ", ".join(missing))
        return res


def kw_score(text: str, keywords: list[tuple[str, float]]) -> float:
    t = text[:60000]
    s = sum(w for rx, w in keywords if re.search(rx, t, re.I | re.M))
    return round(min(s, 0.99), 3)


def money(raw) -> int | None:
    """Amount cell -> paise; None for blank. Raises AmountError for garbage."""
    p, drcr = parse_amount(raw)
    if p is not None and drcr == "dr":
        return -p
    return p


def safe_money(raw) -> int | None:
    try:
        return money(raw)
    except AmountError:
        return None


# ---------------------------------------------------------------- tabular sources

class TabRow:
    def __init__(self, sheet: Sheet, r: int, colmap: dict[str, int]):
        self.sheet, self.r, self.colmap = sheet, r, colmap

    def get(self, key: str):
        return self.sheet.cell(self.r, self.colmap.get(key))

    def text(self, key: str) -> str:
        v = self.get(key)
        return "" if v is None else str(v).strip()

    def ref(self, key: str) -> str | None:
        c = self.colmap.get(key)
        return self.sheet.ref(self.r, c) if c is not None else None

    @property
    def snippet(self) -> str:
        return f"[{self.sheet.ref(self.r, 0)}] {self.sheet.row_text(self.r)}"[:300]

    def provenance(self, *keys: str) -> dict:
        return {"sheet": self.sheet.name, "row": self.r + 1,
                "cells": {k: self.ref(k) for k in keys if self.ref(k)}}

    @property
    def empty(self) -> bool:
        return all(v in (None, "") for v in self.sheet.rows[self.r])

    def first_text(self) -> str:
        for v in self.sheet.rows[self.r]:
            if v not in (None, ""):
                return str(v).strip()
        return ""


def find_table(src: Source, spec: dict[str, list[str]], required: set[str]):
    """First sheet with a matching header -> (sheet, header_row, colmap) or None."""
    for sh in src.sheets:
        h = find_header(sh, spec, required)
        if h:
            return sh, h[0], h[1]
    return None


def iter_rows(sheet: Sheet, header_row: int, colmap: dict[str, int], stop_on_blank: bool = True):
    for r in range(header_row + 1, len(sheet.rows)):
        row = TabRow(sheet, r, colmap)
        if row.empty:
            if stop_on_blank:
                return
            continue
        yield row


def tab_txn(row: TabRow, **kw) -> TxnOut:
    extra = kw.pop("extra", {}) or {}
    extra["source_ref"] = row.provenance(*row.colmap.keys())
    return TxnOut(extra=extra, page_no=None, bbox=None, snippet=row.snippet, **kw)


def pdf_txn(row: Row, amount_key: str | None = None, **kw) -> TxnOut:
    extra = kw.pop("extra", {}) or {}
    if amount_key and row.bbox(amount_key):
        extra["amount_bbox"] = row.bbox(amount_key)
    return TxnOut(extra=extra, page_no=row.page_no, bbox=row.bbox(), snippet=row.snippet[:400], **kw)


def date_of(raw):
    return parse_date(raw)


# ---------------------------------------------------------------- checks

def check_equal(res: ParseResult, code: str, what: str, expected: int | None, actual: int | None,
                fields: tuple[str, ...] = ()) -> bool:
    """Totals reconciliation (F-015): a mismatch raises a warning and lowers confidence of the fields involved."""
    if expected is None or actual is None:
        return True
    if expected != actual:
        res.warn(code, f"{what}: document says {fmt(expected)}, rows give {fmt(actual)} (difference {fmt(expected - actual)})")
        for k in fields:
            res.downgrade(k, CONF_WEAK)
        return False
    return True


def fmt(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    return f"{sign}{abs(paise) // 100}.{abs(paise) % 100:02d}"


def field_value(res: ParseResult, key: str):
    f: FieldOut | None = res.field(key)
    return f.value if f else None
