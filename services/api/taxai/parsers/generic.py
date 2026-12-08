"""Generic label / value capture ("everything else"), run after the typed parser of any document type.

A clearly labelled value the parser has no field for ("Address of the Employer   Plot 12, MIDC", "Place: Pune") is
kept as a non-critical `other.<slug of label>` field with the same evidence as a typed field (page + bbox + line
snippet on text-layer pages; `[cell ref] row` on CSV / XLSX header rows), instead of being dropped.

Safeguards, so these values never act like typed data:
- never critical, confidence `CONF_OTHER` (below typed fields, above the non-critical review threshold): they
  stay `auto`, never enter the review queue and never block a workpaper; typed-field consumers (recon, ITR
  export, tax calculator, workpaper templates) read named keys only;
- money only when the text is unambiguously an amount (two decimals or digit grouping, no Dr/Cr) and parsed by
  the Decimal parser in `taxai.docai.fields`; dates only when the whole value is a date; everything else is text;
- skipped: OCR pages, values already captured as a typed field, transaction rows, table rows (3+ columns),
  headings ("Less:", "Page"), long labels / values, repeated labels; at most `MAX_OTHER` per document.
"""
import re
import unicodedata

from taxai.docai.fields import DATE_PATTERNS, OTHER_PREFIX, parse_date, parse_money
from taxai.parsers.base import FieldOut, ParseResult, union_bbox
from taxai.parsers.layout import WATERMARK_WORDS, Line, Word, group_lines
from taxai.parsers.source import Source

PREFIX = OTHER_PREFIX
MAX_OTHER = 60
CONF_OTHER = 0.7
GAP = 15.0  # points between label and value columns (a word space is ~2-4 pt)
HEADER_ROWS = 25  # rows of a sheet scanned for "label, value" pairs above the table
MAX_LABEL, MAX_LABEL_WORDS, MAX_VALUE, MAX_VALUE_WORDS = 100, 20, 80, 10
_ENUM = re.compile(r"^(?:\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)]\s*)+", re.I)
_NOISE = {"less", "add", "note", "notes", "page", "page no", "sl no", "s no", "sr no", "total", "date time",
          "time", "see", "ref", "remarks", "brought forward", "carried forward", "balance b f", "balance c f"}
_MONEY = re.compile(r"^(?:₹|rs\.?|inr)?\s*\(?-?(?:\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+\.\d{2})\)?$", re.I)
_PAGE = re.compile(r"^(?:page\s*)?\d+\s*(?:of|/)\s*\d+$", re.I)
_REF = re.compile(r"^\[([^\]]+)\]")


def slug(label: str) -> str:
    s = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s[:60].rstrip("_")


def _clean_label(raw: str) -> str | None:
    label = _ENUM.sub("", " ".join(raw.split())).strip(" :-–")
    if not label or len(label) > MAX_LABEL or len(label.split()) > MAX_LABEL_WORDS:
        return None
    if sum(ch.isalpha() for ch in label) < 3 or parse_date(label) or parse_money(label) is not None:
        return None
    if " ".join(re.sub(r"[^a-z ]", " ", label.lower()).split()) in _NOISE:
        return None
    k = slug(label)
    return label if k and re.search(r"[a-z]", k) else None


def _typed_value(raw: str) -> tuple[str, int | None, object]:
    """(data_type, value_paise, value_date) for a value string, conservatively."""
    v = raw.strip()
    if _MONEY.match(v.replace(" ", "")):
        p = parse_money(v)
        if p is not None:
            return "money", p, None
    if any(pat.fullmatch(v) for pat in DATE_PATTERNS):
        d = parse_date(v)
        if d is not None:
            return "date", None, d
    return "text", None, None


def _field(label: str, value: str, **prov) -> FieldOut | None:
    value = " ".join(str(value).split())
    if not value or len(value) > MAX_VALUE or len(value.split()) > MAX_VALUE_WORDS or not re.search(r"\w", value):
        return None
    if _PAGE.match(value):
        return None
    dtype, paise, d = _typed_value(value)
    return FieldOut(PREFIX + slug(label), dtype, value_text=value, value_paise=paise, value_date=d,
                    confidence=CONF_OTHER, critical=False, extractor="generic", **prov)


# ---------------------------------------------------------------- text-layer pages

def _overlaps(a, b) -> bool:
    return bool(a and b) and a[0] < b[2] - 0.5 and b[0] < a[2] - 0.5 and a[1] < b[3] - 0.5 and b[1] < a[3] - 0.5


def _segments(words: list[Word]) -> list[list[Word]]:
    segs: list[list[Word]] = []
    for w in words:
        if segs and w.x0 - segs[-1][-1].x1 < GAP:
            segs[-1].append(w)
        else:
            segs.append([w])
    return segs


def _colon(seg: list[Word]) -> tuple[str, list[Word]] | None:
    i = next((i for i, w in enumerate(seg) if ":" in w.text), None)
    if i is None or not seg[i].text.endswith(":") or i == len(seg) - 1:
        return None  # no colon, "10:30" / "https://...", or a dangling "Label:"
    if any(":" in w.text for w in seg[i + 1:]):
        return None  # "Deductor 1: NAME TAN: X" - several pairs run together, ambiguous
    return " ".join(w.text for w in seg[:i + 1]), seg[i + 1:]


def _pairs(words: list[Word]) -> list[tuple[str, list[Word]]]:
    """(label, value words) pairs on one visual line: every column a "Label: value", or exactly two columns
    (label | value). Anything else (table rows, headings, running text) gives nothing."""
    segs = _segments(words)
    pairs = [_colon(s) for s in segs]
    if all(pairs):
        return pairs
    # two columns; a "label" ending in a bare number ("Unit 7,") is an address or list line, not a label
    if len(segs) == 2 and not any(":" in w.text for w in segs[1]) and not re.fullmatch(r"\d+[,.]?", segs[0][-1].text):
        return [(" ".join(w.text for w in segs[0]), segs[1])]
    return []


def _pdf_fields(src: Source, res: ParseResult) -> list[FieldOut]:
    taken = [(f.page_no, f.bbox) for f in res.fields if f.page_no is not None and f.bbox]
    rows = [(t.page_no, t.bbox) for t in res.transactions if t.page_no is not None and t.bbox]
    out = []
    for p in src.pages:
        if p.get("ocr"):
            continue  # text layer only: OCR'd words are not reliable enough for unreviewed values
        for ln in group_lines(int(p["page_no"]), p.get("words") or []):
            words = [w for w in ln.words if w.text.upper() not in WATERMARK_WORDS]
            if not words:
                continue
            line = Line(ln.page_no, words)
            if any(pg == line.page_no and line.bbox[1] < b[3] and b[1] < line.bbox[3] for pg, b in rows):
                continue  # part of a transaction row
            for raw_label, vwords in _pairs(words):
                box = union_bbox([w.bbox for w in vwords])
                if any(pg == line.page_no and _overlaps(box, b) for pg, b in taken):
                    continue  # already a typed field
                label = _clean_label(raw_label)
                f = label and _field(label, " ".join(w.text for w in vwords), page_no=line.page_no, bbox=box,
                                     snippet=line.text[:300])
                if f:
                    out.append(f)
    return out


# ---------------------------------------------------------------- CSV / XLSX header rows

def _tab_fields(src: Source, res: ParseResult) -> list[FieldOut]:
    used = {m.group(1) for x in [*res.fields, *res.transactions] if x.snippet and (m := _REF.match(x.snippet))}
    out = []
    for sh in src.sheets:
        for r, row in enumerate(sh.rows[:HEADER_ROWS]):
            cells = [(c, v) for c, v in enumerate(row) if v not in (None, "") and str(v).strip()]
            if not cells or any(sh.ref(r, c) in used for c in range(len(row))):
                continue
            if len(cells) == 2 and isinstance(cells[0][1], str):
                (lc, raw_label), (vc, value) = cells
                raw_label = raw_label.rstrip().rstrip(":")
            elif len(cells) == 1 and isinstance(cells[0][1], str) and ": " in cells[0][1]:
                vc = cells[0][0]
                raw_label, value = cells[0][1].split(": ", 1)
            else:
                continue
            label = _clean_label(raw_label)
            if not label:
                continue
            if hasattr(value, "isoformat") and not isinstance(value, str):
                value = value.strftime("%d/%m/%Y")  # a date cell; read back by the date rule below
            f = _field(label, str(value), page_no=None, bbox=None, snippet=f"[{sh.ref(r, vc)}] {sh.row_text(r)}"[:300])
            if f:
                out.append(f)
    return out


def other_fields(src: Source, res: ParseResult) -> list[FieldOut]:
    """`other.*` fields for labelled values the typed parser did not capture (deduplicated, capped)."""
    if src.kind == "pdf":
        found = _pdf_fields(src, res)
    elif src.kind in ("csv", "xlsx"):
        found = _tab_fields(src, res)
    else:
        return []
    have = {f.field_key for f in res.fields}
    out, seen = [], set()
    for f in found:
        key = f.field_key[len(PREFIX):]
        if f.field_key in have or key in have or f.field_key in seen:
            # a label naming a typed field ("Opening Balance" printed twice) or repeated (running page header)
            continue
        seen.add(f.field_key)
        out.append(f)
        if len(out) >= MAX_OTHER:
            break
    return out
