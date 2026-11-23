"""Independent formula checker for exported workbooks (T-007; replaces a LibreOffice recalc).

Reads the saved XLSX back with openpyxl, parses every formula with its own Excel-grammar parser,
rejects #REF!/error literals, unknown functions, missing sheets, out-of-range or reversed ranges,
references outside the used area and circular references, then evaluates SUM / SUBTOTAL / ABS /
MIN / MAX / ROUND and + - * / itself (Decimal arithmetic) and proves each result equals the
engine's integer-paise value. Any formula the engine did not write is also an error (injection guard).
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from openpyxl import load_workbook
from openpyxl.utils import column_index_from_string

CHECKER_VERSION = "taxai-formula-checker/1"
MAX_ROW, MAX_COL = 1_048_576, 16_384
FUNCS = {"SUM", "SUBTOTAL", "ABS", "MIN", "MAX", "ROUND"}

_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<err>\#(?:REF!|VALUE!|DIV/0!|NAME\?|N/A|NUM!|NULL!))
  | (?P<qsheet>'((?:[^']|'')+)'!)
  | (?P<fn>[A-Z][A-Z0-9.]*)\(
  | (?P<sheet>[A-Za-z_][A-Za-z0-9_.]*)!
  | (?P<cell>\$?[A-Z]{1,3}\$?[0-9]+)
  | (?P<num>[0-9]+(?:\.[0-9]+)?)
  | (?P<op>[-+*/(),:])
  | (?P<str>")
  | (?P<bad>.)
""", re.X)
_CELL = re.compile(r"^\$?([A-Z]{1,3})\$?([0-9]+)$")


class FormulaCheckError(Exception):
    pass


def _tokens(src: str) -> list[tuple[str, str]]:
    out = []
    for m in _TOKEN.finditer(src):
        kind = m.lastgroup
        if kind == "ws":
            continue
        if kind == "err":
            raise FormulaCheckError(f"error literal {m.group(0)} in formula")
        if kind == "str":
            raise FormulaCheckError("string literals are not allowed in workpaper formulas")
        if kind == "bad":
            raise FormulaCheckError(f"invalid character '{m.group(0)}'")
        if kind == "qsheet":
            out.append(("sheet", m.group(0)[1:-2].replace("''", "'")))
        elif kind == "sheet":
            out.append(("sheet", m.group("sheet")))
        elif kind == "fn":
            out.append(("fn", m.group("fn")))
        else:
            out.append((kind, m.group(0)))
    return out


def _cell_rc(a: str) -> tuple[int, int]:
    m = _CELL.match(a)
    if not m:
        raise FormulaCheckError(f"invalid cell reference {a}")
    col, row = column_index_from_string(m.group(1)), int(m.group(2))
    if not (1 <= row <= MAX_ROW and 1 <= col <= MAX_COL):
        raise FormulaCheckError(f"reference {a} is outside the worksheet grid")
    return row, col


def parse(src: str, current_sheet: str):
    """Excel formula (without '=') -> AST tuples."""
    toks = _tokens(src)
    i = 0

    def peek():
        return toks[i] if i < len(toks) else ("end", "")

    def take(kind=None, val=None):
        nonlocal i
        t = peek()
        if (kind and t[0] != kind) or (val is not None and t[1] != val):
            raise FormulaCheckError(f"syntax error near '{t[1] or 'end of formula'}'")
        i += 1
        return t

    def expr():
        node = term()
        while peek() in (("op", "+"), ("op", "-")):
            node = ("bin", take()[1], node, term())
        return node

    def term():
        node = unary()
        while peek() in (("op", "*"), ("op", "/")):
            node = ("bin", take()[1], node, unary())
        return node

    def unary():
        if peek() == ("op", "-"):
            take()
            return ("neg", unary())
        if peek() == ("op", "+"):
            take()
            return unary()
        return primary()

    def ref():
        sheet = current_sheet
        if peek()[0] == "sheet":
            sheet = take()[1]
        a = take("cell")[1]
        if peek() == ("op", ":"):
            take()
            if peek()[0] == "sheet":
                raise FormulaCheckError("3-D / cross-sheet ranges are not allowed")
            b = take("cell")[1]
            (r1, c1), (r2, c2) = _cell_rc(a), _cell_rc(b)
            if r2 < r1 or c2 < c1:
                raise FormulaCheckError(f"reversed range {a}:{b}")
            return ("range", sheet, r1, c1, r2, c2)
        r, c = _cell_rc(a)
        return ("cell", sheet, r, c)

    def primary():
        t = peek()
        if t[0] == "num":
            take()
            return ("num", Decimal(t[1]))
        if t[0] in ("sheet", "cell"):
            return ref()
        if t[0] == "fn":
            take()
            name = t[1]
            if name not in FUNCS:
                raise FormulaCheckError(f"function {name} is not supported")
            args = []
            if peek() != ("op", ")"):
                args.append(arg())
                while peek() == ("op", ","):
                    take()
                    args.append(arg())
            take("op", ")")
            return ("fn", name, args)
        if t == ("op", "("):
            take()
            node = expr()
            take("op", ")")
            return node
        raise FormulaCheckError(f"syntax error near '{t[1] or 'end of formula'}'")

    def arg():
        return expr()

    node = expr()
    if i != len(toks):
        raise FormulaCheckError(f"syntax error near '{peek()[1]}'")
    return node


def _refs(node):
    if node[0] in ("cell", "range"):
        yield node
    elif node[0] == "bin":
        yield from _refs(node[2])
        yield from _refs(node[3])
    elif node[0] == "neg":
        yield from _refs(node[1])
    elif node[0] == "fn":
        for a in node[2]:
            yield from _refs(a)


class _Evaluator:
    def __init__(self, wb):
        self.wb = wb
        self.memo: dict[tuple[str, int, int], Decimal | None] = {}
        self.visiting: set[tuple[str, int, int]] = set()
        self.parsed: dict[tuple[str, int, int], tuple] = {}

    def ast(self, sheet: str, r: int, c: int, src: str):
        key = (sheet, r, c)
        if key not in self.parsed:
            self.parsed[key] = parse(src[1:], sheet)
        return self.parsed[key]

    def raw(self, sheet: str, r: int, c: int):
        if sheet not in self.wb.sheetnames:
            raise FormulaCheckError(f"reference to missing sheet '{sheet}'")
        ws = self.wb[sheet]
        if r > ws.max_row or c > ws.max_column:
            raise FormulaCheckError(f"reference {sheet}!R{r}C{c} is outside the sheet's used range")
        return ws.cell(row=r, column=c).value

    def is_subtotal(self, v) -> bool:
        return isinstance(v, str) and v.startswith("=") and "SUBTOTAL(" in v.upper()

    def cell(self, sheet: str, r: int, c: int) -> Decimal | str | None:
        """Numeric value of a cell, None for empty, the str for text."""
        key = (sheet, r, c)
        if key in self.memo:
            return self.memo[key]
        v = self.raw(sheet, r, c)
        if isinstance(v, str) and v.startswith("="):
            if key in self.visiting:
                raise FormulaCheckError(f"circular reference through {sheet}!R{r}C{c}")
            self.visiting.add(key)
            out = self.ev(self.ast(sheet, r, c, v))
            self.visiting.discard(key)
        elif v is None:
            out = None
        elif isinstance(v, bool):
            raise FormulaCheckError("boolean in arithmetic")
        elif isinstance(v, (int, float, Decimal)):
            try:
                out = Decimal(str(v))
            except InvalidOperation:
                raise FormulaCheckError(f"invalid number in {sheet}!R{r}C{c}")
        elif isinstance(v, (date, datetime)):
            out = ("date",)
        else:
            out = str(v)
        self.memo[key] = out
        return out

    def scalar(self, node) -> Decimal:
        v = self.ev(node)
        return v

    def _num(self, v, where="value") -> Decimal:
        if v is None:
            return Decimal(0)
        if isinstance(v, Decimal):
            return v
        raise FormulaCheckError(f"#VALUE!: non-numeric {where} used in arithmetic")

    def _collect(self, node, skip_subtotals=False) -> list[Decimal]:
        if node[0] == "range":
            _, sheet, r1, c1, r2, c2 = node
            vals = []
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    if skip_subtotals and self.is_subtotal(self.raw(sheet, r, c)):
                        continue
                    v = self.cell(sheet, r, c)
                    if isinstance(v, Decimal):
                        vals.append(v)  # SUM ignores text / blanks, like Excel
            return vals
        if node[0] == "cell":
            v = self.cell(node[1], node[2], node[3])
            return [v] if isinstance(v, Decimal) else []
        return [self._num(self.ev(node))]

    def ev(self, node) -> Decimal:
        k = node[0]
        if k == "num":
            return node[1]
        if k == "cell":
            return self._num(self.cell(node[1], node[2], node[3]), "cell")
        if k == "range":
            raise FormulaCheckError("a range can only be used inside a function")
        if k == "neg":
            return -self.ev(node[1])
        if k == "bin":
            a, b = self.ev(node[2]), self.ev(node[3])
            op = node[1]
            if op == "+":
                return a + b
            if op == "-":
                return a - b
            if op == "*":
                return a * b
            if b == 0:
                raise FormulaCheckError("#DIV/0!")
            return a / b
        if k == "fn":
            name, args = node[1], node[2]
            if name == "SUM":
                return sum((v for a in args for v in self._collect(a)), Decimal(0))
            if name == "SUBTOTAL":
                if not args or args[0][0] != "num" or int(args[0][1]) not in (9, 109):
                    raise FormulaCheckError("only SUBTOTAL(9|109, ...) (sum) is supported")
                return sum((v for a in args[1:] for v in self._collect(a, skip_subtotals=True)), Decimal(0))
            if name == "ABS":
                if len(args) != 1:
                    raise FormulaCheckError("ABS takes one argument")
                return abs(self.ev(args[0]))
            if name in ("MIN", "MAX"):
                vals = [v for a in args for v in self._collect(a)]
                if not vals:
                    return Decimal(0)
                return min(vals) if name == "MIN" else max(vals)
            if name == "ROUND":
                if len(args) != 2:
                    raise FormulaCheckError("ROUND takes two arguments")
                digits = int(self.ev(args[1]))
                return self.ev(args[0]).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        raise FormulaCheckError(f"unsupported expression {k}")


def check(data: bytes, assertions: dict[str, int], formula_cells: set[str] | None = None) -> dict:
    """Return a report; `ok` is True only if every formula parses, resolves and equals the engine value."""
    errors: list[dict] = []
    wb = load_workbook(io.BytesIO(data), data_only=False)
    ev = _Evaluator(wb)
    found: dict[str, tuple[str, int, int]] = {}
    scanned = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                scanned += 1
                v = cell.value
                if cell.data_type == "e" or (isinstance(v, str) and v.strip() in
                                             ("#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A", "#NUM!", "#NULL!")):
                    errors.append({"cell": f"{ws.title}!{cell.coordinate}", "message": f"error value {v}"})
                if cell.data_type == "f" or (isinstance(v, str) and v.startswith("=") and cell.data_type != "s"):
                    found[f"{ws.title}!{cell.coordinate}"] = (ws.title, cell.row, cell.column)
    for key, (sheet, r, c) in found.items():
        src = wb[sheet].cell(row=r, column=c).value
        if formula_cells is not None and key not in formula_cells:
            errors.append({"cell": key, "message": "unexpected formula (not written by the engine)"})
        try:
            node = ev.ast(sheet, r, c, src)
            for ref in _refs(node):
                if ref[1] not in wb.sheetnames:
                    raise FormulaCheckError(f"reference to missing sheet '{ref[1]}'")
                if ref[0] == "range":
                    ev.raw(ref[1], ref[4], ref[5])
                else:
                    ev.raw(ref[1], ref[2], ref[3])
            ev.cell(sheet, r, c)
        except FormulaCheckError as e:
            errors.append({"cell": key, "message": f"{src}: {e}"})
    checked = 0
    for key, expected in assertions.items():
        if key not in found:
            errors.append({"cell": key, "message": "expected a formula here"})
            continue
        sheet, r, c = found[key]
        try:
            got = ev.cell(sheet, r, c)
        except FormulaCheckError:
            continue  # already reported above
        checked += 1
        if not isinstance(got, Decimal):
            errors.append({"cell": key, "message": "formula did not evaluate to a number"})
            continue
        paise = got * 100
        if paise != paise.to_integral_value() or int(paise) != expected:
            errors.append({"cell": key, "message": f"workbook total {got} != engine total {Decimal(expected) / 100}"})
    return {"ok": not errors, "checker": CHECKER_VERSION, "formulas_checked": len(found),
            "assertions_checked": checked, "cells_scanned": scanned, "errors": errors,
            "checked_at": datetime.now(timezone.utc).isoformat()}
