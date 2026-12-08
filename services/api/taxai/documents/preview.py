"""Source preview for documents without page images (F-011): CSV / XLSX rows, text lines and JSON nodes.

Evidence for tabular and text sources carries its location as the snippet prefix written by the parsers:
`[row 57 col 1]` (CSV), `[Purchase Register!A15]` (XLSX), `[line 15]` (text), `[$.data.docdata.b2b[3]]` (JSON).
The preview shows the rows around that location with the exact row (and cell) highlighted, read from the
stored file, so a reviewer sees the value in its context instead of a one-line snippet.
"""
import json
import re

from taxai.parsers.tabular import decode_text, read_csv, read_xlsx

WINDOW = 12          # rows / lines shown either side of the referenced one
MAX_COLS = 30
MAX_CELL = 120
MAX_JSON_CHARS = 6000

_CSV_RE = re.compile(r"^row (\d+) col (\d+)$")
_XLSX_RE = re.compile(r"^(.+)!([A-Z]{1,3})(\d+)$")
_LINE_RE = re.compile(r"^line (\d+)$")


def parse_ref(snippet: str | None) -> str | None:
    """The bracketed location at the start of a snippet (brackets inside JSON paths are balanced)."""
    if not snippet or not snippet.startswith("["):
        return None
    depth = 0
    for i, ch in enumerate(snippet):
        depth += ch == "["
        depth -= ch == "]"
        if depth == 0:
            return snippet[1:i]
    return None


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def _cell(v) -> str:
    s = "" if v is None else str(v)
    return s if len(s) <= MAX_CELL else s[:MAX_CELL - 1] + "…"


def _table(sheet, target_row: int | None, target_col: int | None) -> dict:
    """target_row / target_col are 0-based; None shows the top of the sheet without a highlight."""
    rows = sheet.rows
    centre = target_row if target_row is not None else 0
    lo, hi = max(0, centre - WINDOW), min(len(rows), centre + WINDOW + 1)
    if target_row is None:
        lo, hi = 0, min(len(rows), 2 * WINDOW)
    out = []
    if lo > 0 and rows:  # keep the first row visible: it is usually the header
        out.append({"n": 1, "cells": [_cell(v) for v in rows[0][:MAX_COLS]], "highlight": False, "gap_after": lo > 1})
    for r in range(lo, hi):
        out.append({"n": r + 1, "cells": [_cell(v) for v in rows[r][:MAX_COLS]], "highlight": r == target_row})
    return {"kind": "table", "sheet": sheet.name, "rows": out, "total_rows": len(rows),
            "highlight_row": None if target_row is None else target_row + 1,
            "highlight_col": None if target_col is None else target_col + 1}


def _lines(text: str, target: int | None) -> dict:
    lines = text.splitlines()
    centre = (target - 1) if target else 0
    lo, hi = (max(0, centre - WINDOW), min(len(lines), centre + WINDOW + 1)) if target else (0, min(len(lines), 2 * WINDOW))
    return {"kind": "text", "total_lines": len(lines), "highlight_line": target,
            "lines": [{"n": i + 1, "text": lines[i][:400], "highlight": target == i + 1} for i in range(lo, hi)]}


_PATH_TOKEN = re.compile(r"\.([A-Za-z_][\w\-]*)|\[(\d+)\]")


def _json(data: bytes, path: str | None) -> dict:
    doc = json.loads(decode_text(data))
    node, crumbs, ok = doc, ["$"], True
    if path and path.startswith("$"):
        for m in _PATH_TOKEN.finditer(path[1:]):
            key, idx = m.group(1), m.group(2)
            try:
                node = node[key] if key is not None else node[int(idx)]
            except (KeyError, IndexError, TypeError, ValueError):
                ok = False
                break
            crumbs.append(key if key is not None else f"[{idx}]")
    if not path or not ok:
        node = doc
    text = json.dumps(node, indent=2, ensure_ascii=False, default=str)
    truncated = len(text) > MAX_JSON_CHARS
    return {"kind": "json", "path": path if ok else None, "breadcrumbs": crumbs if ok else ["$"],
            "text": text[:MAX_JSON_CHARS], "truncated": truncated, "highlight": bool(path and ok)}


def build(mime: str, filename: str, data: bytes, ref: str | None) -> dict:
    """Preview for a stored file. Raises ValueError for formats with page images (PDF / images)."""
    name = (filename or "").lower()
    if mime == "text/csv" or name.endswith(".csv"):
        m = _CSV_RE.match(ref or "")
        return _table(read_csv(data), int(m.group(1)) - 1 if m else None, int(m.group(2)) - 1 if m else None)
    if "spreadsheetml" in (mime or "") or name.endswith(".xlsx"):
        sheets = read_xlsx(data)
        m = _XLSX_RE.match(ref or "")
        sheet = next((s for s in sheets if m and s.name == m.group(1)), sheets[0] if sheets else None)
        if sheet is None:
            return {"kind": "table", "sheet": None, "rows": [], "total_rows": 0, "highlight_row": None, "highlight_col": None}
        hit = m and sheet.name == m.group(1)
        out = _table(sheet, int(m.group(3)) - 1 if hit else None, _col_index(m.group(2)) if hit else None)
        out["sheets"] = [s.name for s in sheets]
        return out
    if mime == "application/json" or name.endswith(".json"):
        return _json(data, ref if ref and ref.startswith("$") else None)
    if (mime or "").startswith("text/") or name.endswith((".txt", ".xml")):
        m = _LINE_RE.match(ref or "")
        return _lines(decode_text(data), int(m.group(1)) if m else None)
    raise ValueError("this file type has page images; use the page image instead")
