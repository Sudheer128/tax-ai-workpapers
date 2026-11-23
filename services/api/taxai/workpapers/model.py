"""Renderer-independent workbook model.

A Model is a list of sheets; a sheet is a list of rows; a row is a list of cells. Money is
always integer paise. Cells are one of:

- text / date / blank
- money / int literal: a value taken from a document. Must carry `ref=(ref_type, ref_id)`
  so it links to its evidence (F-011, T-003).
- formula: an AST over *named* cells (Ref / Rng). `expected` holds the engine's paise value,
  which the formula checker later proves the Excel formula reproduces (T-007).

Formulas never contain code: the AST only has integer constants, cell references, ranges,
+ - * and SUM/ABS/MIN/MAX, so a template cannot do anything but arithmetic.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from openpyxl.utils import get_column_letter

HEADER_ROWS = 6  # rows 1-5 carry the F-029 header + status banner; row 6 blank
FUNCS = {"SUM", "ABS", "MIN", "MAX"}


class ModelError(Exception):
    pass


# ---------------------------------------------------------------- formula AST

@dataclass(frozen=True)
class Num:
    v: int


@dataclass(frozen=True)
class Ref:
    name: str


@dataclass(frozen=True)
class Rng:
    a: str
    b: str


@dataclass(frozen=True)
class Bin:
    op: str  # + - *
    l: Any
    r: Any


@dataclass(frozen=True)
class Neg:
    x: Any


@dataclass(frozen=True)
class Fn:
    name: str
    args: tuple


def refs_of(node) -> set[str]:
    if isinstance(node, Ref):
        return {node.name}
    if isinstance(node, Rng):
        return {node.a, node.b}
    if isinstance(node, Bin):
        return refs_of(node.l) | refs_of(node.r)
    if isinstance(node, Neg):
        return refs_of(node.x)
    if isinstance(node, Fn):
        out = set()
        for a in node.args:
            out |= refs_of(a)
        return out
    return set()


def ast_json(node):
    if isinstance(node, Num):
        return ["num", node.v]
    if isinstance(node, Ref):
        return ["ref", node.name]
    if isinstance(node, Rng):
        return ["rng", node.a, node.b]
    if isinstance(node, Bin):
        return ["bin", node.op, ast_json(node.l), ast_json(node.r)]
    if isinstance(node, Neg):
        return ["neg", ast_json(node.x)]
    if isinstance(node, Fn):
        return ["fn", node.name, [ast_json(a) for a in node.args]]
    raise ModelError(f"bad formula node {node!r}")


# ---------------------------------------------------------------- cells / sheets

@dataclass
class Cell:
    kind: str = "blank"  # blank | text | date | money | int | formula
    value: Any = None
    ref: tuple[str, str] | None = None
    formula: Any = None
    expected: int | None = None
    name: str | None = None
    style: str = ""  # title | header | total | subtotal | warn | ok | stale
    basis: str | None = None  # how the linked value relates to its evidence (sources sheet)

    def to_json(self) -> dict:
        d: dict = {"k": self.kind}
        if self.value is not None:
            d["v"] = self.value.isoformat() if isinstance(self.value, date) else self.value
        if self.ref:
            d["ref"] = list(self.ref)
        if self.formula is not None:
            d["f"] = ast_json(self.formula)
            d["expected"] = self.expected
        if self.name:
            d["name"] = self.name
        if self.style:
            d["s"] = self.style
        if self.basis:
            d["basis"] = self.basis
        return d


def text(v, style: str = "") -> Cell:
    return Cell("text", "" if v is None else str(v), style=style)


def money(paise: int | None, ref: tuple[str, str] | None, name: str | None = None, basis: str | None = None,
          style: str = "") -> Cell:
    if paise is None:
        return Cell("blank")
    if not isinstance(paise, int) or isinstance(paise, bool):
        raise ModelError("money must be integer paise")
    if ref is None:
        raise ModelError("a money literal must link to its evidence")
    return Cell("money", paise, ref=ref, name=name, basis=basis, style=style)


def integer(v: int | None, ref: tuple[str, str] | None) -> Cell:
    if v is None:
        return Cell("blank")
    if ref is None:
        return Cell("text", str(v))
    return Cell("int", int(v), ref=ref)


def dt(v: date | str | None) -> Cell:
    if v is None:
        return Cell("blank")
    if isinstance(v, str):
        v = date.fromisoformat(v)
    return Cell("date", v)


def formula(node, expected: int | None = None, name: str | None = None, style: str = "",
            ref: tuple[str, str] | None = None) -> Cell:
    return Cell("formula", formula=node, expected=expected, name=name, style=style, ref=ref)


@dataclass
class Sheet:
    name: str
    title: str = ""
    rows: list[list[Cell]] = field(default_factory=list)
    widths: list[int] = field(default_factory=list)

    def add(self, *cells: Cell) -> int:
        self.rows.append(list(cells))
        return len(self.rows) - 1

    def blank(self) -> None:
        self.rows.append([])


@dataclass
class Model:
    meta: dict
    sheets: list[Sheet] = field(default_factory=list)
    ref_index: dict = field(default_factory=dict)  # "transaction:<id>" -> evidence info

    # ---- layout
    def positions(self) -> dict[str, tuple[str, int, int]]:
        """name -> (sheet, excel_row, excel_col)."""
        out: dict[str, tuple[str, int, int]] = {}
        for sh in self.sheets:
            for r, row in enumerate(sh.rows):
                for c, cell in enumerate(row):
                    if cell.name:
                        if cell.name in out:
                            raise ModelError(f"duplicate cell name '{cell.name}'")
                        out[cell.name] = (sh.name, HEADER_ROWS + 1 + r, c + 1)
        return out

    def sheet(self, name: str) -> Sheet:
        for s in self.sheets:
            if s.name == name:
                return s
        raise ModelError(f"no sheet {name}")

    # ---- engine evaluation (paise)
    def finalize(self) -> None:
        """Compute every formula's paise value from the named cells and check it against the value the
        engine already derived directly (both must agree before anything is written)."""
        pos = self.positions()
        by_pos: dict[tuple[str, int, int], Cell] = {}
        for sh in self.sheets:
            for r, row in enumerate(sh.rows):
                for c, cell in enumerate(row):
                    by_pos[(sh.name, HEADER_ROWS + 1 + r, c + 1)] = cell
        memo: dict[int, int] = {}
        visiting: set[int] = set()

        def cell_value(cell: Cell) -> int:
            if cell.kind == "money":
                return cell.value
            if cell.kind == "formula":
                key = id(cell)
                if key in memo:
                    return memo[key]
                if key in visiting:
                    raise ModelError("circular formula reference")
                visiting.add(key)
                v = ev(cell.formula)
                visiting.discard(key)
                memo[key] = v
                return v
            if cell.kind == "blank":
                return 0
            raise ModelError(f"non-money cell ({cell.kind}) used in arithmetic")

        def named(name: str) -> Cell:
            if name not in pos:
                raise ModelError(f"formula references unknown cell '{name}'")
            return by_pos[pos[name]]

        def rng(a: str, b: str) -> list[int]:
            sa, ra, ca = pos[a] if a in pos else (None, 0, 0)
            sb, rb, cb = pos[b] if b in pos else (None, 0, 0)
            if sa is None or sb is None:
                raise ModelError(f"range references unknown cell '{a}:{b}'")
            if sa != sb or ca != cb or rb < ra:
                raise ModelError("ranges must be one column on one sheet, top to bottom")
            vals = []
            for r in range(ra, rb + 1):
                cell = by_pos.get((sa, r, ca))
                if cell is None or cell.kind in ("blank", "text", "date"):
                    continue  # SUM ignores text and blanks, as Excel does
                vals.append(cell_value(cell))
            return vals

        def ev(node) -> int:
            if isinstance(node, Num):
                return node.v
            if isinstance(node, Ref):
                return cell_value(named(node.name))
            if isinstance(node, Neg):
                return -ev(node.x)
            if isinstance(node, Bin):
                lv, rv = ev(node.l), ev(node.r)
                return lv + rv if node.op == "+" else lv - rv if node.op == "-" else lv * rv
            if isinstance(node, Fn):
                vals: list[int] = []
                for a in node.args:
                    vals.extend(rng(a.a, a.b) if isinstance(a, Rng) else [ev(a)])
                if node.name == "SUM":
                    return sum(vals)
                if node.name == "ABS":
                    if len(vals) != 1:
                        raise ModelError("ABS takes one argument")
                    return abs(vals[0])
                if node.name in ("MIN", "MAX"):
                    if not vals:
                        return 0
                    return min(vals) if node.name == "MIN" else max(vals)
            raise ModelError(f"unsupported formula node {node!r}")

        for sh in self.sheets:
            for row in sh.rows:
                for cell in row:
                    if cell.kind == "formula":
                        v = cell_value(cell)
                        if cell.expected is None:
                            cell.expected = v
                        elif cell.expected != v:
                            raise ModelError(f"engine total {cell.expected} != formula value {v} for {cell.name}")

    def to_json(self) -> dict:
        return {"meta": self.meta,
                "sheets": [{"name": s.name, "title": s.title, "rows": [[c.to_json() for c in row] for row in s.rows]}
                           for s in self.sheets]}

    def content_hash(self, label: dict) -> str:
        blob = json.dumps({"model": self.to_json(), "label": label}, sort_keys=True, default=str,
                          separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()


# ---------------------------------------------------------------- Excel rendering of formulas

def _quote_sheet(name: str) -> str:
    return "'" + name.replace("'", "''") + "'"


def addr(pos: tuple[str, int, int], current_sheet: str, absolute: bool = False) -> str:
    sheet, r, c = pos
    col = get_column_letter(c)
    a = f"${col}${r}" if absolute else f"{col}{r}"
    return a if sheet == current_sheet else f"{_quote_sheet(sheet)}!{a}"


def to_excel(node, positions: dict, current_sheet: str) -> str:
    def go(n, parent_prec=0) -> str:
        if isinstance(n, Num):
            return str(n.v)
        if isinstance(n, Ref):
            return addr(positions[n.name], current_sheet)
        if isinstance(n, Rng):
            a, b = positions[n.a], positions[n.b]
            s = addr(a, current_sheet)
            return f"{s}:{get_column_letter(b[2])}{b[1]}"
        if isinstance(n, Neg):
            return f"-{go(n.x, 3)}"
        if isinstance(n, Bin):
            prec = 1 if n.op in "+-" else 2
            s = f"{go(n.l, prec)}{n.op}{go(n.r, prec + (1 if n.op == '-' else 0))}"
            return f"({s})" if prec < parent_prec else s
        if isinstance(n, Fn):
            return f"{n.name}({','.join(go(a) for a in n.args)})"
        raise ModelError(f"bad node {n!r}")
    return "=" + go(node)
