"""Model -> editable, formula-driven XLSX (F-023), deterministic bytes (F-058).

Every sheet starts with the F-029 header (tax year, regulation version, rule packs, template
version) and a status banner: DRAFT until the workpaper is approved (F-039). Every number taken
from a document links to `{web_origin}/evidence/{field|transaction}/{id}` and has a row on the
Sources sheet (F-011, T-003). Totals are live Excel formulas; the formula checker (verify.py)
proves they equal the engine's paise totals.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from taxai.workpapers.engine import rupees
from taxai.workpapers.model import HEADER_ROWS, Model, to_excel

MONEY_FMT = "#,##0.00"
SOURCES_SHEET = "Sources"
FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)

_F_TITLE = Font(bold=True, size=12)
_F_BOLD = Font(bold=True)
_F_LINK = Font(color="0563C1", underline="single")
_F_WARN = Font(bold=True, color="C00000")
_F_OK = Font(bold=True, color="2E7D32")
_FILL_HEAD = PatternFill("solid", fgColor="E7E6E6")
_FILL_DRAFT = PatternFill("solid", fgColor="FDE9D9")
_FILL_APPROVED = PatternFill("solid", fgColor="E2EFDA")
_FILL_STALE = PatternFill("solid", fgColor="FFF2CC")
_TOP = Border(top=Side(style="thin"))


@dataclass
class Rendered:
    data: bytes
    assertions: dict[str, int]  # "Sheet!A1" -> expected paise for every formula cell
    formula_cells: set[str]
    sources: list[dict] = field(default_factory=list)  # one row per linked cell


def evidence_url(web_origin: str, ref_type: str, ref_id: str) -> str:
    return f"{web_origin.rstrip('/')}/evidence/{ref_type}/{ref_id}"


def banner(label: dict) -> str:
    if label.get("state") == "approved":
        return f"APPROVED by {label.get('approved_by') or 'reviewer'} on {label.get('approved_at', '')[:10]}"
    return ("DRAFT: not approved. Prepared by " + (label.get("prepared_by") or "preparer") +
            "; requires reviewer approval before reliance or filing.")


def header_lines(meta: dict, label: dict) -> list[str]:
    rp = ", ".join(meta.get("rule_packs") or []) or "none"
    return [
        meta.get("title", "Workpaper"),
        f"Client: {meta.get('client', '')} | Engagement: {meta.get('engagement', '')}",
        f"{meta['tax_year_label']} | Regulation: {meta['regulation']} ({meta['tax_law']}) | Rule packs: {rp}",
        f"Template: {meta['template_code']} v{meta['template_version']} | Engine: {meta['engine_version']}"
        f" | Generated: {label.get('generated_at', '')[:19]}",
        banner(label),
    ]


def clean(v: str) -> str:
    return ILLEGAL_CHARACTERS_RE.sub("", v)


def _set_text(cell, v: str) -> None:
    cell.value = clean(v)
    cell.data_type = "s"  # never let document text become a formula (CSV/formula injection)


def _write_header(ws, meta: dict, label: dict, width: int) -> None:
    lines = header_lines(meta, label)
    for i, line in enumerate(lines, start=1):
        c = ws.cell(row=i, column=1)
        _set_text(c, line)
        c.font = _F_TITLE if i == 1 else Font(italic=i in (2, 3, 4))
    b = ws.cell(row=5, column=1)
    approved = label.get("state") == "approved"
    b.font = _F_OK if approved else _F_WARN
    for col in range(1, max(width, 6) + 1):
        ws.cell(row=5, column=col).fill = _FILL_APPROVED if approved else _FILL_DRAFT
    ws.sheet_properties.tabColor = "70AD47" if approved else "C00000"


def render(model: Model, label: dict, web_origin: str) -> Rendered:
    pos = model.positions()
    wb = Workbook()
    wb.remove(wb.active)
    assertions: dict[str, int] = {}
    fcells: set[str] = set()
    sources: list[dict] = []
    for sh in model.sheets:
        ws = wb.create_sheet(sh.name)
        width = max((len(r) for r in sh.rows), default=1)
        _write_header(ws, model.meta, label, width)
        widths = [10] * (width + 1)
        for r, row in enumerate(sh.rows):
            er = HEADER_ROWS + 1 + r
            for c, cell in enumerate(row):
                x = ws.cell(row=er, column=c + 1)
                if cell.kind == "text":
                    _set_text(x, cell.value)
                    widths[c] = max(widths[c], min(len(cell.value), 60))
                elif cell.kind == "date":
                    x.value = cell.value
                    x.number_format = "dd-mm-yyyy"
                    widths[c] = max(widths[c], 12)
                elif cell.kind == "money":
                    x.value = Decimal(cell.value) / 100
                    x.number_format = MONEY_FMT
                    widths[c] = max(widths[c], 16)
                elif cell.kind == "int":
                    x.value = int(cell.value)
                elif cell.kind == "formula":
                    x.value = to_excel(cell.formula, pos, sh.name)
                    x.number_format = MONEY_FMT
                    key = f"{sh.name}!{x.coordinate}"
                    assertions[key] = cell.expected
                    fcells.add(key)
                    widths[c] = max(widths[c], 16)
                if cell.ref:
                    url = evidence_url(web_origin, cell.ref[0], cell.ref[1])
                    x.hyperlink = url
                    x.font = _F_LINK
                    info = model.ref_index.get(f"{cell.ref[0]}:{cell.ref[1]}", {})
                    sources.append({"sheet": sh.name, "cell": x.coordinate, "kind": cell.kind,
                                    "value": cell.expected if cell.kind == "formula" else cell.value,
                                    "basis": cell.basis or cell.kind, "url": url, **info})
                st = cell.style
                if st == "title":
                    x.font = _F_TITLE
                elif st == "header":
                    x.font, x.fill = _F_BOLD, _FILL_HEAD
                elif st in ("total", "subtotal"):
                    x.font, x.border = _F_BOLD, _TOP
                elif st == "warn":
                    x.font = _F_WARN
                elif st == "ok":
                    x.font = _F_OK
                elif st == "stale":
                    x.fill = _FILL_STALE
        for i, w in enumerate(widths[:width], start=1):
            ws.column_dimensions[get_column_letter(i)].width = w + 2
        ws.freeze_panes = f"A{HEADER_ROWS + 1}"
    _sources_sheet(wb, model, label, sources)
    wb.properties.creator = "TaxAI Workpapers"
    gen = label.get("generated_at") or "2000-01-01T00:00:00"
    wb.properties.created = wb.properties.modified = datetime.fromisoformat(gen[:19])
    buf = io.BytesIO()
    wb.save(buf)
    return Rendered(_deterministic(buf.getvalue(), gen[:19]), assertions, fcells, sources)


SOURCE_COLS = ("#", "Sheet", "Cell", "Value", "Basis", "Ref type", "Ref id", "Document", "Page", "BBox (pt)",
               "Snippet", "Parser version", "Evidence")


def _sources_sheet(wb, model: Model, label: dict, sources: list[dict]) -> None:
    ws = wb.create_sheet(SOURCES_SHEET)
    _write_header(ws, model.meta, label, len(SOURCE_COLS))
    r0 = HEADER_ROWS + 1
    for c, h in enumerate(SOURCE_COLS, start=1):
        x = ws.cell(row=r0, column=c)
        _set_text(x, h)
        x.font, x.fill = _F_BOLD, _FILL_HEAD
    for i, s in enumerate(sources, start=1):
        v = s["value"]
        shown = rupees(v) if s["kind"] in ("money", "formula") and isinstance(v, int) else str(v)
        vals = [str(i), s["sheet"], s["cell"], shown, s["basis"], s.get("ref_type") or "", s.get("ref_id") or "",
                s.get("document") or "", "" if s.get("page_no") is None else str(s["page_no"]),
                "" if not s.get("bbox") else ",".join(f"{float(b):.1f}" for b in s["bbox"]),
                (s.get("snippet") or "")[:300], s.get("parser_version") or "", s["url"]]
        for c, v in enumerate(vals, start=1):
            _set_text(ws.cell(row=r0 + i, column=c), v)
        link = ws.cell(row=r0 + i, column=len(vals))
        link.hyperlink, link.font = s["url"], _F_LINK
    for i, w in enumerate((5, 18, 8, 16, 18, 11, 38, 30, 6, 22, 50, 12, 60), start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = f"A{r0 + 1}"


_DT_RE = re.compile(rb"(<dcterms:(created|modified)[^>]*>)[^<]*(</dcterms:\2>)")


def _deterministic(data: bytes, stamp: str) -> bytes:
    """Rewrite the zip with fixed entry times and frozen document timestamps so the same model and label
    always produce the same bytes (lets /reproduce compare file hashes)."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            body = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                body = _DT_RE.sub(lambda m: m.group(1) + stamp.encode() + b"Z" + m.group(3), body)
            zi = zipfile.ZipInfo(info.filename, date_time=FIXED_ZIP_TIME)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            z.writestr(zi, body)
    return out.getvalue()
