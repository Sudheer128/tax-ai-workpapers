"""Layout helpers over PDF word boxes (from sandbox `pdf_extract` or OCR pages).

- `TextDoc` groups words into visual lines (keeping each word's box) so a regex match on a line maps back
  to the exact words, giving a bbox and snippet for every extracted value (AI-03 evidence locator).
- `extract_table` reads multi-page tables: it recognises (repeated) header rows on every page, assigns words
  to columns by position, keeps wrapped cell text with its row, and separates special rows
  (opening / brought-forward / carried-forward / totals) from data rows (F-015).
"""
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from taxai.parsers.base import union_bbox
from taxai.parsers.money import is_amount_token, parse_date


@dataclass
class Word:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def bbox(self) -> list[float]:
        return [self.x0, self.y0, self.x1, self.y1]

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    page_no: int
    words: list[Word]
    text: str = ""
    spans: list[tuple[int, int]] = field(default_factory=list)

    def __post_init__(self):
        parts, pos = [], 0
        for w in self.words:
            parts.append(w.text)
            self.spans.append((pos, pos + len(w.text)))
            pos += len(w.text) + 1
        self.text = " ".join(parts)

    @property
    def bbox(self):
        return union_bbox([w.bbox for w in self.words])

    @property
    def y(self) -> float:
        return sum(w.y1 for w in self.words) / len(self.words)

    def words_in(self, start: int, end: int) -> list[Word]:
        return [w for w, (s, e) in zip(self.words, self.spans) if s < end and e > start]


@dataclass
class Hit:
    text: str
    page_no: int
    bbox: list[float] | None
    snippet: str
    line: Line | None = None


WATERMARK_WORDS = {"SYNTHETIC", "SAMPLE"}


def group_lines(page_no: int, raw_words: list, tol: float = 3.0) -> list[Line]:
    words = [Word(float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]).replace("\xa0", " ").strip())
             for w in raw_words if str(w[4]).strip()]
    words.sort(key=lambda w: (w.y1, w.x0))
    rows: list[list[Word]] = []
    for w in words:
        if rows and abs(rows[-1][-1].y1 - w.y1) <= tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    out = []
    for r in rows:
        r.sort(key=lambda w: w.x0)
        out.append(Line(page_no, r))
    return out


class TextDoc:
    def __init__(self, pages: list[dict]):
        self.pages = pages or []
        self.lines: list[Line] = []
        self.page_lines: dict[int, list[Line]] = {}
        for p in self.pages:
            ls = group_lines(int(p["page_no"]), p.get("words") or [])
            self.page_lines[int(p["page_no"])] = ls
            self.lines.extend(ls)

    @property
    def text(self) -> str:
        return "\n".join(l.text for l in self.lines)

    def search(self, pattern: str, group: int | str = 1, flags=re.I, page: int | None = None,
               after: Line | None = None) -> Hit | None:
        for h in self.search_all(pattern, group, flags, page, after):
            return h
        return None

    def search_all(self, pattern: str, group: int | str = 1, flags=re.I, page: int | None = None,
                   after: Line | None = None):
        rx = re.compile(pattern, flags)
        started = after is None
        for ln in self.lines:
            if not started:
                started = ln is after
                continue
            if page is not None and ln.page_no != page:
                continue
            for m in rx.finditer(ln.text):
                s, e = m.span(group)
                if s < 0:
                    continue
                ws = ln.words_in(s, e)
                yield Hit(m.group(group), ln.page_no, union_bbox([w.bbox for w in ws]), ln.text, ln)


# ---------------------------------------------------------------- tables

def _norm_tok(s: str) -> str:
    return re.sub(r"[^\w/]+", "", s.lower(), flags=re.UNICODE)


@dataclass
class Col:
    key: str
    x0: float
    x1: float
    numeric: bool
    lo: float = 0.0
    hi: float = 0.0


def match_header(line: Line, spec: dict[str, list[str]], numeric: set[str]) -> list[Col]:
    """Find header columns on a line. `spec` maps column key -> alias phrases (longest tried first)."""
    toks = [_norm_tok(w.text) for w in line.words]
    used = [False] * len(toks)
    cols: list[Col] = []
    for key, aliases in spec.items():
        found = None
        for alias in sorted(aliases, key=lambda a: -len(a.split())):
            at = [_norm_tok(t) for t in alias.split()]
            n = len(at)
            for i in range(len(toks) - n + 1):
                if all(not used[i + k] and toks[i + k] == at[k] for k in range(n)):
                    found = (i, i + n)
                    break
            if found:
                break
        if found:
            i, j = found
            for k in range(i, j):
                used[k] = True
            ws = line.words[i:j]
            cols.append(Col(key, min(w.x0 for w in ws), max(w.x1 for w in ws), key in numeric))
    cols.sort(key=lambda c: c.x0)
    for a, b in zip(cols, cols[1:]):
        # Text columns are usually left-aligned under a short header while the previous column's text runs on
        # well past its header, so the boundary sits just left of the next header (not at the midpoint).
        gap = max(b.x0 - a.x1, 0.0)
        cut = b.x0 - min(6.0, gap / 4)
        a.hi, b.lo = cut, cut
    if cols:
        cols[0].lo, cols[-1].hi = -1e9, 1e9
    return cols


@dataclass
class Row:
    page_no: int
    cells: dict[str, list[Word]]
    lines: list[Line]
    kind: str = "data"  # data | special
    label: str = ""

    def text(self, key: str) -> str:
        return " ".join(w.text for w in self.cells.get(key, [])).strip()

    def bbox(self, key: str | None = None):
        if key is None:
            return union_bbox([l.bbox for l in self.lines])
        return union_bbox([w.bbox for w in self.cells.get(key, [])])

    @property
    def snippet(self) -> str:
        return " | ".join(l.text for l in self.lines)


def assign_words(words: list[Word], cols: list[Col]) -> dict[str, list[Word]]:
    cells: dict[str, list[Word]] = {}
    num_cols = [c for c in cols if c.numeric]
    for w in words:
        target = None
        if num_cols and is_amount_token(w.text):
            best = min(num_cols, key=lambda c: abs(c.x1 - w.x1))
            if abs(best.x1 - w.x1) <= 25 or best.lo <= w.xc <= best.hi:
                target = best
        if target is None:
            target = next((c for c in cols if c.lo <= w.xc < c.hi), cols[-1])
        cells.setdefault(target.key, []).append(w)
    return cells


SPECIAL_RX = re.compile(
    r"(?i)(opening\s+balance|balance\s+b/?f|brought\s+forward|b/f|carried\s+forward|c/f|closing\s+balance|"
    r"^total|grand\s+total|प्रारंभिक\s+शेष|अंतिम\s+शेष|कुल)")


DEFAULT_STOP = (r"^page\s+\d+(\s+of\s+\d+)?$|synthetic\s+sample|computer[- ]generated|^continued|"
                r"^\*+\s*end\s+of\s+statement|^statement\s+summary")


def extract_table(doc: TextDoc, spec: dict[str, list[str]], *, numeric: set[str], required: set[str],
                  start_key: str = "date", stop: str | None = None,
                  is_start: Callable[[str], bool] | None = None,
                  continuation_keys: set[str] | None = None) -> tuple[list[Row], list[Row], list[Line]]:
    """Return (data_rows, special_rows, trailer_lines) across all pages, in reading order."""
    is_start = is_start or (lambda s: parse_date(s) is not None)
    stop_rx = re.compile(f"(?:{stop})|(?:{DEFAULT_STOP})" if stop else DEFAULT_STOP, re.I)
    rows: list[Row] = []
    specials: list[Row] = []
    trailer: list[Line] = []
    for page_no in sorted(doc.page_lines):
        cols: list[Col] = []
        current: Row | None = None
        for ln in doc.page_lines[page_no]:
            if all(w.text.upper() in WATERMARK_WORDS for w in ln.words):
                continue
            hdr = match_header(ln, spec, numeric)
            if {c.key for c in hdr} >= required:
                cols, current = hdr, None
                continue
            if not cols:
                continue
            if stop_rx.search(ln.text):
                cols, current = [], None
                trailer.append(ln)
                continue
            cells = assign_words(ln.words, cols)
            first = " ".join(w.text for w in cells.get(start_key, [])).strip()
            first_tok = cells.get(start_key, [None])[0]
            if first and (is_start(first) or (first_tok is not None and is_start(first_tok.text))):
                current = Row(page_no, cells, [ln])
                rows.append(current)
                continue
            if SPECIAL_RX.search(ln.text):
                specials.append(Row(page_no, cells, [ln], kind="special", label=SPECIAL_RX.search(ln.text).group(1)))
                current = None
                continue
            has_num = any(is_amount_token(w.text) for w in ln.words)
            ck = continuation_keys or set()
            if current is not None and not has_num and set(cells) <= (ck or set(cells)):
                for k, ws in cells.items():
                    current.cells.setdefault(k, []).extend(ws)
                current.lines.append(ln)
                continue
            trailer.append(ln)
    return rows, specials, trailer
