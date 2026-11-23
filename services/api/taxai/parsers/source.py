"""A document as seen by parsers, with lazily decoded views (PDF lines, CSV rows, XLSX sheets, JSON) and
helpers that turn located values into FieldOut rows with provenance."""
import json
import re
from decimal import Decimal
from functools import cached_property

from taxai.parsers.base import CONF_EXACT, CONF_TEXT, FieldOut, ParseResult
from taxai.parsers.layout import Hit, TextDoc
from taxai.parsers.money import AmountError, norm_year, parse_amount, parse_date
from taxai.parsers.tabular import Sheet, decode_text, label_value, read_csv, read_xlsx

MAX_JSON_BYTES = 50 * 1024 * 1024


class Source:
    def __init__(self, filename: str, mime: str | None, data: bytes, pages: list[dict] | None = None):
        self.filename = filename or ""
        self.mime = mime or ""
        self.data = data or b""
        self._pages = pages

    @cached_property
    def kind(self) -> str:
        ext = self.filename.rsplit(".", 1)[-1].lower() if "." in self.filename else ""
        head = self.data[:8]
        if head.startswith(b"%PDF-"):
            return "pdf"
        if head.startswith(b"PK\x03\x04"):
            return "xlsx"
        if head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff"):
            return "image"
        if ext == "json" or self.mime == "application/json":
            return "json"
        if ext == "csv" or self.mime == "text/csv":
            return "csv"
        stripped = decode_text(self.data[:400]).lstrip()
        if stripped.startswith("{") or stripped.startswith("["):
            return "json"
        return "txt"

    # ------------------------------------------------------------ views
    @property
    def pages(self) -> list[dict]:
        if self._pages is None:
            if self.kind == "pdf":
                from taxai.sandbox import run
                self._pages = run("pdf_extract", self.data)["pages"]
            else:
                self._pages = []
        return self._pages

    @cached_property
    def doc(self) -> TextDoc:
        return TextDoc(self.pages)

    @cached_property
    def text(self) -> str:
        if self.kind in ("pdf", "image"):
            return "\n".join(p.get("text") or "" for p in self.pages) or self.doc.text
        if self.kind == "xlsx":
            return "\n".join(",".join("" if v is None else str(v) for v in r) for s in self.sheets for r in s.rows[:400])
        return decode_text(self.data[:2_000_000])

    @cached_property
    def sheets(self) -> list[Sheet]:
        if self.kind == "xlsx":
            return read_xlsx(self.data)
        if self.kind in ("csv", "txt"):
            return [read_csv(self.data)]
        return []

    @cached_property
    def json(self):
        if len(self.data) > MAX_JSON_BYTES:
            raise ValueError("JSON too large")
        return json.loads(decode_text(self.data), parse_float=Decimal)

    @property
    def is_tabular(self) -> bool:
        return self.kind in ("csv", "xlsx")


# ---------------------------------------------------------------- field builders

def _typed(key: str, dtype: str, raw, critical: bool, conf: float, **prov) -> FieldOut | None:
    f = FieldOut(key, dtype, critical=critical, confidence=conf, **prov)
    if dtype == "money":
        try:
            p, drcr = parse_amount(raw)
        except AmountError:
            return None
        if p is None:
            return None
        if drcr == "dr":
            p = -p
        f.value_paise, f.value_text = p, str(raw).strip()
    elif dtype == "date":
        d = parse_date(raw)
        if d is None:
            return None
        f.value_date, f.value_text = d, str(raw).strip()
    elif dtype == "year":
        y = norm_year(str(raw))
        if y is None:
            return None
        f.data_type, f.value_text = "text", y
    elif dtype == "id":
        v = re.sub(r"\s+", "", str(raw)).upper()
        if not v:
            return None
        f.value_text = v
    else:
        v = " ".join(str(raw).split())
        if not v:
            return None
        f.value_text = v
    return f


def field_from_hit(key: str, dtype: str, hit: Hit | None, critical: bool = False, conf: float = CONF_TEXT) -> FieldOut | None:
    if hit is None:
        return None
    return _typed(key, dtype, hit.text, critical, conf, page_no=hit.page_no, bbox=hit.bbox, snippet=hit.snippet[:300])


def pdf_field(res: ParseResult, src: Source, key: str, pattern: str, dtype: str = "text", critical: bool = False,
              group: int | str = 1, **kw) -> FieldOut | None:
    """Find `pattern` (regex with a capture group for the value) in the text layer; first parseable hit wins."""
    for hit in src.doc.search_all(pattern, group, **kw):
        f = field_from_hit(key, dtype, hit, critical)
        if f is not None:
            res.fields.append(f)
            return f
    return None


def cell_field(key: str, dtype: str, sheet: Sheet, r: int, c: int, critical: bool = False,
               conf: float = CONF_EXACT) -> FieldOut | None:
    raw = sheet.cell(r, c)
    if raw is None or raw == "":
        return None
    return _typed(key, dtype, raw, critical, conf, page_no=None, bbox=None,
                  snippet=f"[{sheet.ref(r, c)}] {sheet.row_text(r)}"[:300])


def tab_field(res: ParseResult, sheet: Sheet, key: str, labels: list[str], dtype: str = "text", critical: bool = False,
              max_rows: int | None = None) -> FieldOut | None:
    lv = label_value(sheet, labels, max_rows)
    if lv is None:
        return None
    raw, r, c = lv
    f = _typed(key, dtype, raw, critical, CONF_EXACT, page_no=None, bbox=None,
               snippet=f"[{sheet.ref(r, c)}] {sheet.row_text(r)}"[:300])
    if f is not None:
        res.fields.append(f)
    return f


def json_field(res: ParseResult, key: str, value, path: str, dtype: str = "text", critical: bool = False) -> FieldOut | None:
    if value is None or value == "":
        return None
    f = _typed(key, dtype, value, critical, CONF_EXACT, page_no=None, bbox=None, snippet=f"[{path}] {value}"[:300])
    if f is not None:
        res.fields.append(f)
    return f


def add_computed(res: ParseResult, key: str, paise: int, snippet: str, critical: bool = False, conf: float = CONF_EXACT):
    """A total derived from parsed rows (e.g. sum of debits) when the document prints none. Marked as computed."""
    res.fields.append(FieldOut(key, "money", value_text=None, value_paise=paise, confidence=conf, critical=critical,
                               snippet=f"computed: {snippet}", extractor="computed"))
