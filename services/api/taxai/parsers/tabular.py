"""CSV / XLSX tables with cell-level provenance (sheet!A1 references) for structured exports."""
import csv
import io
import re
from dataclasses import dataclass

MAX_ROWS = 200_000


def col_letter(i: int) -> str:
    """0-based column index -> Excel letters."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


@dataclass
class Sheet:
    name: str | None  # None for CSV
    rows: list[list]  # raw cell values

    def ref(self, r: int, c: int) -> str:
        """r, c are 0-based. CSV -> 'row 12 col 3'; XLSX -> 'Sheet!C12'."""
        if self.name is None:
            return f"row {r + 1} col {c + 1}"
        return f"{self.name}!{col_letter(c)}{r + 1}"

    def row_text(self, r: int) -> str:
        return ",".join("" if v is None else str(v) for v in self.rows[r]).rstrip(",")

    def cell(self, r: int, c: int | None):
        if c is None or r >= len(self.rows) or c >= len(self.rows[r]):
            return None
        v = self.rows[r][c]
        return v.strip() if isinstance(v, str) else v


def decode_text(data: bytes) -> str:
    return data.decode("utf-8-sig", errors="replace")


def read_csv(data: bytes, delimiter: str | None = None) -> Sheet:
    text = decode_text(data)
    if delimiter is None:
        head = text[:4096]
        delimiter = max([",", ";", "\t", "|", "^"], key=head.count)
    rows = []
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        rows.append(row)
        if len(rows) > MAX_ROWS:
            raise ValueError("file too large")
    return Sheet(None, rows)


_xlsx_cache: dict[str, list[Sheet]] = {}


def read_xlsx(data: bytes) -> list[Sheet]:
    """Workbooks are opened only inside the sandbox child process (F-053)."""
    import hashlib
    from taxai.sandbox import run
    key = hashlib.sha256(data).hexdigest()
    if key not in _xlsx_cache:
        out = run("xlsx_read", data)
        if len(_xlsx_cache) > 32:
            _xlsx_cache.clear()
        _xlsx_cache[key] = [Sheet(s["name"], s["rows"]) for s in out["sheets"]]
    return _xlsx_cache[key]


def _norm(v) -> str:
    return re.sub(r"[^\w]+", " ", str(v or "").lower(), flags=re.UNICODE).strip()


def find_header(sheet: Sheet, spec: dict[str, list[str]], required: set[str],
                max_scan: int = 60) -> tuple[int, dict[str, int]] | None:
    """Locate the header row: returns (row_index, {key: column_index}). Aliases match whole cell text."""
    for r, row in enumerate(sheet.rows[:max_scan]):
        cells = [_norm(v) for v in row]
        colmap: dict[str, int] = {}
        for key, aliases in spec.items():
            al = {_norm(a) for a in aliases}
            for c, v in enumerate(cells):
                if v and v in al and c not in colmap.values():
                    colmap[key] = c
                    break
        if required <= set(colmap):
            return r, colmap
    return None


def label_value(sheet: Sheet, labels: list[str], max_rows: int | None = None):
    """Preamble 'Label, value' or 'Label: value' cells. Returns (value, row, col) or None."""
    al = [_norm(a) for a in labels]
    rows = sheet.rows if max_rows is None else sheet.rows[:max_rows]
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v is None:
                continue
            nv = _norm(v)
            for a in al:
                if nv == a:
                    for c2 in range(c + 1, len(row)):
                        if row[c2] not in (None, ""):
                            return row[c2], r, c2
                elif isinstance(v, str) and nv.startswith(a + " ") and ":" in v:
                    return v.split(":", 1)[1].strip(), r, c
    return None
