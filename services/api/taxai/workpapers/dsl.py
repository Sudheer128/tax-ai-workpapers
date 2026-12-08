"""Workpaper template DSL: schema, formula language and validator.

A template is pure data (JSON). There is no code, no Excel function other than SUM/ABS/MIN/MAX,
and no external reference, so templates from the marketplace (F-063) or the NL builder (F-038)
are sandboxed by construction.

    {"code": "bank_tieout", "version": "1.0.0", "name": "...", "description": "...",
     "engagement_types": ["income_tax"],
     "lookups": {"tds_sections": {"ITA1961": {"194J": "..."}, "ITA2025": {...}}},
     "sheets": [{"name": "Tie-out", "title": "...", "blocks": [<block>, ...]}]}

Blocks:
- summary   {"type","id","title","rows":[{"id","label","formula","note"?}]}
- tieout    summary + {"difference": <row id>, "tolerance_paise": int}
- schedule  {"type","id","title","source":"transactions"|"fields","filter":{...},
             "columns":[{"key","header","field","money"?,"total"?,"lookup"?}],"sort":[field,...]}
- exceptions{"type","id","title","filter":{"recon_kind":[...],"status":[...],"severity":[...]}}
- sources   {"type","id","title"}            document index
- notes     {"type","id","title"}            engagement workpaper notes (stale roll-forward notes flagged)

Formulas use `{name}` references: a summary/tieout row id, or `<schedule id>.total.<column key>`.
Grammar: expr := term (('+'|'-') term)* ; term := unary ('*' unary)* ;
unary := '-' unary | INT | '{' name '}' | FUNC '(' expr (',' expr)* ')' | '(' expr ')'.
Integer constants may only multiply a value (or be a lone 0): money is never typed into a template.
"""
from __future__ import annotations

import json
import re

from taxai.workpapers.model import FUNCS, Bin, Fn, Neg, Num, Ref, refs_of

CODE_RE = re.compile(r"^[a-z][a-z0-9_]{2,59}$")
VERSION_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
SHEET_BAD = re.compile(r"[\[\]:*?/\\]")
RESERVED_SHEETS = {"sources", "roll-forward"}
MAX_TEMPLATE_BYTES = 200_000
MAX_TEXT = 300
FORMULA_CHARS = ("=", "+", "-", "@", "\t", "\r")

SOURCE_KINDS = {"bank", "ledger", "ais", "tis", "26as", "form16", "gstr2b", "purchase", "sales", "invoice",
                "salary_slip", "rent_receipt", "capital_gains"}
DOC_TYPES = {"bank_statement", "ledger", "form16", "ais", "tis", "form26as", "gstr2b", "purchase_register",
             "sales_register", "invoice", "salary_slip", "capital_gains", "rent_receipt", "investment_proof", "other"}
RECON_KINDS = {"bank_vs_books", "ais_vs_books", "26as_vs_books", "form16_vs_26as", "gstr2b_vs_books",
               "form16_vs_salary_slips", "ais_vs_26as", "tis_vs_ais", "ais_interest_vs_bank", "capital_gains_vs_ais",
               "rent_vs_hra"}
FIELD_STATUSES = {"auto", "needs_review", "confirmed", "corrected"}
EXC_STATUSES = {"open", "resolved", "waived", "obsolete"}  # obsolete: no longer occurs on rerun (RECON)
SEVERITIES = {"low", "medium", "high", "critical"}

# Columns a schedule may show. value: (kind) where kind is money | text | date | int
TXN_FIELDS = {
    "txn_date": "date", "description": "text", "counterparty": "text", "reference": "text", "tax_id": "text",
    "section": "text", "account_code": "text", "direction": "text", "source_kind": "text", "document": "text",
    "page_no": "int", "amount_paise": "money", "tax_paise": "money", "balance_paise": "money",
    "debit_paise": "money", "credit_paise": "money", "signed_paise": "money",
}
TXN_EXTRA_RE = re.compile(r"^extra\.[a-z][a-z0-9_]{0,40}$")  # extra.igst_paise (money if ends _paise)
FIELD_FIELDS = {
    "document": "text", "doc_type": "text", "field_key": "text", "value_text": "text", "value_date": "date",
    "value_paise": "money", "page_no": "int", "status": "text", "confidence": "text", "snippet": "text",
    "critical": "text",
}
TXN_FILTERS = {"source_kind": SOURCE_KINDS, "doc_type": DOC_TYPES, "section": None, "account_code": None,
               "direction": {"dr", "cr"}}
FIELD_FILTERS = {"field_key": None, "doc_type": DOC_TYPES, "status": FIELD_STATUSES}
EXC_FILTERS = {"recon_kind": RECON_KINDS, "status": EXC_STATUSES, "severity": SEVERITIES}

# Canonical extracted-field keys the parsers produce (DOCAI-A, docs/open-items/parsers.md). Unknown keys fail
# "fields exist". Keys already present in the firm's data (e.g. AIS `summary.<code>`, generic `other.<label>`
# captures) are accepted as well; an `other.*` key no document has produced yet is unknown.
FIELD_KEYS = {
    # Form 16
    "employer_name", "employer_tan", "employer_pan", "employee_name", "employee_pan", "assessment_year", "tax_year",
    "period_from", "period_to", "gross_salary", "standard_deduction", "income_chargeable_salaries",
    "total_taxable_income", "tax_payable", "tds_part_b", "tds_total",
    # Form 16 Part B (also deduction_80c ... deduction_80ttb, professional_tax, house_property_income and
    # income_other_sources below)
    "salary_17_1", "perquisites_17_2", "profits_17_3", "exemption_10_5", "exemption_10_13a", "exemption_10_other",
    "exemption_10_total", "salary_current_employer", "entertainment_allowance", "deductions_16_total",
    "other_income_reported", "gross_total_income", "deduction_80ccc", "deduction_80ccd1", "deduction_80ccd2",
    "deduction_80e", "deduction_via_other", "deduction_via_total", "tax_on_total_income", "rebate_87a", "surcharge",
    "health_education_cess", "tax_payable_before_relief", "relief_89", "tax_regime",
    # salary slip
    "pay_period", "basic", "hra", "special_allowance", "gross_earnings", "provident_fund", "professional_tax", "tds",
    "total_deductions", "net_pay",
    # Form 26AS / 168, AIS, TIS
    "pan", "assessee_name", "financial_year", "form_variant", "total_tds", "total_amount_paid",
    # bank / ledger
    "bank_name", "account_masked", "ifsc", "account_holder", "opening_balance", "closing_balance", "total_debits",
    "total_credits", "entity_name", "ledger_name", "total_debit", "total_credit",
    # GST: GSTR-2B, registers, invoices
    "gstin", "return_period", "total_taxable_value", "total_igst", "total_cgst", "total_sgst", "total_invoice_value",
    "supplier_name", "supplier_gstin", "buyer_name", "buyer_gstin", "invoice_number", "invoice_date",
    "place_of_supply", "taxable_value", "igst", "cgst", "sgst", "total_amount", "itc_available",
    # rent receipt, capital gains
    "receipt_no", "receipt_date", "tenant_name", "landlord_name", "landlord_pan", "rent_amount", "property_address",
    "broker_name", "client_pan", "total_sale_value", "total_cost", "stcg_total", "ltcg_total",
    # reviewer-entered heads used by the ITR export (INTEG) and the tax calculator (AI)
    "deduction_80c", "deduction_80ccd1b", "deduction_80d", "deduction_80g", "deduction_80tta", "deduction_80ttb",
    "advance_tax", "self_assessment_tax", "interest_income", "house_property_income", "income_other_sources",
}

TOP_KEYS = {"code", "version", "name", "description", "engagement_types", "lookups", "sheets"}
SHEET_KEYS = {"name", "title", "blocks"}
BLOCK_KEYS = {
    "summary": {"type", "id", "title", "rows"},
    "tieout": {"type", "id", "title", "rows", "difference", "tolerance_paise"},
    "schedule": {"type", "id", "title", "source", "filter", "columns", "sort"},
    "exceptions": {"type", "id", "title", "filter"},
    "sources": {"type", "id", "title"},
    "notes": {"type", "id", "title"},
}
ROW_KEYS = {"id", "label", "formula", "note"}
COL_KEYS = {"key", "header", "field", "money", "total", "lookup"}


class FormulaError(ValueError):
    pass


# ---------------------------------------------------------------- formula parser

_TOK = re.compile(r"\s*(?:(\d+)|\{([a-z0-9_.]+)\}|([A-Z]+)\s*\(|(.))")


def parse_formula(src: str):
    if not isinstance(src, str) or not src.strip():
        raise FormulaError("formula must be a non-empty string")
    if len(src) > 500:
        raise FormulaError("formula too long")
    toks: list[tuple[str, str]] = []
    pos = 0
    s = src.rstrip()
    while pos < len(s):
        m = _TOK.match(s, pos)
        if not m:
            raise FormulaError(f"cannot parse formula near '{s[pos:pos + 10]}'")
        pos = m.end()
        if m.group(1) is not None:
            toks.append(("num", m.group(1)))
        elif m.group(2) is not None:
            toks.append(("ref", m.group(2)))
        elif m.group(3) is not None:
            if m.group(3) not in FUNCS:
                raise FormulaError(f"function {m.group(3)} is not allowed (allowed: {', '.join(sorted(FUNCS))})")
            toks.append(("fn", m.group(3)))
        else:
            ch = m.group(4)
            if ch not in "+-*(),":
                raise FormulaError(f"character '{ch}' is not allowed in formulas")
            toks.append(("op", ch))
    i = 0

    def peek():
        return toks[i] if i < len(toks) else ("end", "")

    def take(kind=None, val=None):
        nonlocal i
        t = peek()
        if (kind and t[0] != kind) or (val and t[1] != val):
            raise FormulaError(f"unexpected '{t[1] or 'end'}' in formula")
        i += 1
        return t

    def expr():
        node = term()
        while peek() in (("op", "+"), ("op", "-")):
            op = take()[1]
            node = Bin(op, node, term())
        return node

    def term():
        node = unary()
        while peek() == ("op", "*"):
            take()
            rhs = unary()
            if not (isinstance(node, Num) or isinstance(rhs, Num)):
                raise FormulaError("'*' needs an integer constant on one side (no money × money)")
            node = Bin("*", node, rhs)
        return node

    def unary():
        t = peek()
        if t == ("op", "-"):
            take()
            return Neg(unary())
        if t[0] == "num":
            take()
            return Num(int(t[1]))
        if t[0] == "ref":
            take()
            return Ref(t[1])
        if t[0] == "fn":
            take()
            args = [expr()]
            while peek() == ("op", ","):
                take()
                args.append(expr())
            take("op", ")")
            if t[1] == "ABS" and len(args) != 1:
                raise FormulaError("ABS takes exactly one argument")
            return Fn(t[1], tuple(args))
        if t == ("op", "("):
            take()
            node = expr()
            take("op", ")")
            return node
        raise FormulaError(f"unexpected '{t[1] or 'end'}' in formula")

    node = expr()
    if i != len(toks):
        raise FormulaError(f"unexpected '{peek()[1]}' in formula")
    _check_constants(node, top=True)
    return node


def _check_constants(node, top=False, in_mul=False):
    if isinstance(node, Num):
        if not in_mul and not (top and node.v == 0):
            raise FormulaError("integer constants may only multiply a value (money is never typed into a template)")
        if node.v > 10_000:
            raise FormulaError("constant too large")
        return
    if isinstance(node, Bin):
        m = node.op == "*"
        _check_constants(node.l, in_mul=m)
        _check_constants(node.r, in_mul=m)
    elif isinstance(node, Neg):
        _check_constants(node.x, in_mul=in_mul, top=top)
    elif isinstance(node, Fn):
        for a in node.args:
            _check_constants(a)


# ---------------------------------------------------------------- validator

def column_kind(source: str, fld: str) -> str | None:
    if source == "transactions":
        if fld in TXN_FIELDS:
            return TXN_FIELDS[fld]
        if TXN_EXTRA_RE.match(fld):
            return "money" if fld.endswith("_paise") else "text"
        return None
    return FIELD_FIELDS.get(fld)


def defined_names(tpl: dict) -> dict[str, str]:
    """name -> kind ('row' | 'total') for every referencable value in a (structurally valid) template."""
    out: dict[str, str] = {}
    for sh in tpl.get("sheets") or []:
        for b in (sh.get("blocks") or []) if isinstance(sh, dict) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") in ("summary", "tieout"):
                for r in b.get("rows") or []:
                    if isinstance(r, dict) and isinstance(r.get("id"), str):
                        out[r["id"]] = "row"
            if b.get("type") == "schedule":
                for c in b.get("columns") or []:
                    if isinstance(c, dict) and c.get("total"):
                        out[f"{b.get('id')}.total.{c.get('key')}"] = "total"
    return out


class _Report:
    def __init__(self):
        self.errors: list[dict] = []
        self.warnings: list[dict] = []
        self.failed: set[str] = set()

    def err(self, check: str, path: str, msg: str):
        self.errors.append({"check": check, "path": path, "message": msg})
        self.failed.add(check)

    def warn(self, path: str, msg: str):
        self.warnings.append({"path": path, "message": msg})


def _txt(rep: _Report, path: str, v, required=True):
    if v is None and not required:
        return
    if not isinstance(v, str) or (required and not v.strip()):
        rep.err("schema", path, "must be a non-empty string")
        return
    if len(v) > MAX_TEXT:
        rep.err("schema", path, f"longer than {MAX_TEXT} characters")
    if v.lstrip().startswith(FORMULA_CHARS):
        rep.err("sandbox", path, "text must not start with a formula character (= + - @)")


def _keys(rep: _Report, path: str, obj: dict, allowed: set[str], required: set[str]):
    for k in obj:
        if k not in allowed:
            rep.err("sandbox", f"{path}.{k}", "unknown key (only declarative DSL keys are allowed)")
    for k in required - set(obj):
        rep.err("schema", f"{path}.{k}", "required")


def validate(tpl, known_field_keys: set[str] | None = None, compile_check: bool = True) -> dict:
    """Validate a template. Checks: schema, sandbox, fields_exist, formulas_compile, sources_resolve.

    compile_check=True additionally builds the template against an empty engagement, writes the
    workbook and runs the Excel formula checker over it, so "formulas compile" is proven on real output.
    """
    rep = _Report()
    if not isinstance(tpl, dict):
        rep.err("schema", "$", "template must be a JSON object")
        return _finish(rep)
    try:
        size = len(json.dumps(tpl))
    except (TypeError, ValueError):
        rep.err("schema", "$", "template must be plain JSON")
        return _finish(rep)
    if size > MAX_TEMPLATE_BYTES:
        rep.err("schema", "$", "template too large")
        return _finish(rep)
    field_keys = FIELD_KEYS | (known_field_keys or set())
    _keys(rep, "$", tpl, TOP_KEYS, {"code", "version", "name", "sheets"})
    if not (isinstance(tpl.get("code"), str) and CODE_RE.match(tpl["code"])):
        rep.err("schema", "$.code", "code must be lower_snake_case, 3-60 characters")
    if not (isinstance(tpl.get("version"), str) and VERSION_RE.match(tpl["version"])):
        rep.err("schema", "$.version", "version must look like 1.0.0")
    _txt(rep, "$.name", tpl.get("name"))
    _txt(rep, "$.description", tpl.get("description"), required=False)
    lookups = tpl.get("lookups") or {}
    if not isinstance(lookups, dict):
        rep.err("schema", "$.lookups", "must be an object")
        lookups = {}
    for ln, lv in lookups.items():
        if not ID_RE.match(str(ln)) or not isinstance(lv, dict):
            rep.err("schema", f"$.lookups.{ln}", "lookup must be {tax_law: {key: label}}")
            continue
        for law, table in lv.items():
            if law not in ("ITA1961", "ITA2025", "*") or not isinstance(table, dict):
                rep.err("schema", f"$.lookups.{ln}.{law}", "keys must be ITA1961, ITA2025 or *, values objects")
                continue
            for k, label in table.items():
                _txt(rep, f"$.lookups.{ln}.{law}.{k}", label)

    sheets = tpl.get("sheets")
    if not isinstance(sheets, list) or not (1 <= len(sheets) <= 20):
        rep.err("schema", "$.sheets", "1-20 sheets required")
        return _finish(rep)
    sheet_names: set[str] = set()
    ids: set[str] = set()
    names = defined_names(tpl)
    formulas: dict[str, object] = {}  # row id -> ast
    n_blocks = 0
    for si, sh in enumerate(sheets):
        sp = f"$.sheets[{si}]"
        if not isinstance(sh, dict):
            rep.err("schema", sp, "sheet must be an object")
            continue
        _keys(rep, sp, sh, SHEET_KEYS, {"name", "blocks"})
        nm = sh.get("name")
        if not isinstance(nm, str) or not nm.strip() or len(nm) > 28 or SHEET_BAD.search(nm) or nm.startswith("'"):
            rep.err("schema", f"{sp}.name", "sheet name: 1-28 characters, none of []:*?/\\")
        elif nm.lower() in RESERVED_SHEETS or nm.lower() in sheet_names:
            rep.err("schema", f"{sp}.name", "sheet name is reserved or duplicated")
        else:
            sheet_names.add(nm.lower())
        _txt(rep, f"{sp}.title", sh.get("title"), required=False)
        blocks = sh.get("blocks")
        if not isinstance(blocks, list) or not (1 <= len(blocks) <= 30):
            rep.err("schema", f"{sp}.blocks", "1-30 blocks required")
            continue
        for bi, b in enumerate(blocks):
            n_blocks += 1
            bp = f"{sp}.blocks[{bi}]"
            if not isinstance(b, dict) or b.get("type") not in BLOCK_KEYS:
                rep.err("sandbox", bp, f"block type must be one of {', '.join(sorted(BLOCK_KEYS))}")
                continue
            t = b["type"]
            _keys(rep, bp, b, BLOCK_KEYS[t], {"type", "id"})
            bid = b.get("id")
            if not (isinstance(bid, str) and ID_RE.match(bid)):
                rep.err("schema", f"{bp}.id", "id must be lower_snake_case")
            elif bid in ids:
                rep.err("schema", f"{bp}.id", f"duplicate id '{bid}'")
            else:
                ids.add(bid)
            _txt(rep, f"{bp}.title", b.get("title"), required=False)
            if t in ("summary", "tieout"):
                rows = b.get("rows")
                if not isinstance(rows, list) or not (1 <= len(rows) <= 100):
                    rep.err("schema", f"{bp}.rows", "1-100 rows required")
                    continue
                row_ids = set()
                for ri, r in enumerate(rows):
                    rp = f"{bp}.rows[{ri}]"
                    if not isinstance(r, dict):
                        rep.err("schema", rp, "row must be an object")
                        continue
                    _keys(rep, rp, r, ROW_KEYS, {"id", "label", "formula"})
                    rid = r.get("id")
                    if not (isinstance(rid, str) and ID_RE.match(rid)):
                        rep.err("schema", f"{rp}.id", "id must be lower_snake_case")
                    elif rid in ids:
                        rep.err("schema", f"{rp}.id", f"duplicate id '{rid}'")
                    else:
                        ids.add(rid)
                        row_ids.add(rid)
                    _txt(rep, f"{rp}.label", r.get("label"))
                    _txt(rep, f"{rp}.note", r.get("note"), required=False)
                    try:
                        ast = parse_formula(r.get("formula"))
                    except FormulaError as e:
                        rep.err("formulas_compile", f"{rp}.formula", str(e))
                        continue
                    for ref in refs_of(ast):
                        if ref not in names:
                            rep.err("sources_resolve", f"{rp}.formula",
                                    f"'{{{ref}}}' does not resolve to a row or a schedule total column")
                    if isinstance(rid, str):
                        formulas[rid] = ast
                if t == "tieout":
                    if b.get("difference") not in row_ids:
                        rep.err("sources_resolve", f"{bp}.difference", "must name one of this block's rows")
                    tol = b.get("tolerance_paise", 0)
                    if not isinstance(tol, int) or isinstance(tol, bool) or not (0 <= tol <= 10_000_00):
                        rep.err("schema", f"{bp}.tolerance_paise", "integer paise between 0 and 1000000")
            elif t == "schedule":
                _validate_schedule(rep, bp, b, lookups, field_keys)
            elif t == "exceptions":
                _validate_filter(rep, f"{bp}.filter", b.get("filter") or {}, EXC_FILTERS)
    if n_blocks > 120:
        rep.err("schema", "$.sheets", "too many blocks")
    # cycles among summary rows
    graph = {k: {r for r in refs_of(v) if names.get(r) == "row"} for k, v in formulas.items()}
    state: dict[str, int] = {}

    def visit(n, trail):
        if state.get(n) == 1:
            rep.err("formulas_compile", "$", "circular reference: " + " -> ".join(trail + [n]))
            return
        if state.get(n) == 2:
            return
        state[n] = 1
        for m in graph.get(n, ()):
            visit(m, trail + [n])
        state[n] = 2

    for n in graph:
        visit(n, [])
    if compile_check and not rep.errors:
        _compile_check(rep, tpl)
    return _finish(rep)


def _validate_filter(rep: _Report, path: str, flt, allowed: dict):
    if not isinstance(flt, dict):
        rep.err("schema", path, "filter must be an object")
        return
    for k, v in flt.items():
        if k not in allowed:
            rep.err("sources_resolve", f"{path}.{k}", f"unknown filter (allowed: {', '.join(sorted(allowed))})")
            continue
        vals = v if isinstance(v, list) else [v]
        if not vals or not all(isinstance(x, str) and x and len(x) <= 60 for x in vals):
            rep.err("schema", f"{path}.{k}", "filter values must be non-empty strings")
            continue
        if allowed[k] is not None:
            for x in vals:
                if x not in allowed[k]:
                    rep.err("sources_resolve", f"{path}.{k}", f"'{x}' is not a known {k}")


def _validate_schedule(rep: _Report, bp: str, b: dict, lookups: dict, field_keys: set[str]):
    src = b.get("source")
    if src not in ("transactions", "fields"):
        rep.err("sources_resolve", f"{bp}.source", "source must be 'transactions' or 'fields'")
        return
    flt = b.get("filter") or {}
    _validate_filter(rep, f"{bp}.filter", flt, TXN_FILTERS if src == "transactions" else FIELD_FILTERS)
    if src == "fields" and isinstance(flt, dict):
        fks = flt.get("field_key")
        if not fks:
            rep.err("fields_exist", f"{bp}.filter.field_key", "a fields schedule must select field_key(s)")
        for fk in (fks if isinstance(fks, list) else [fks] if fks else []):
            if isinstance(fk, str) and fk not in field_keys:
                rep.err("fields_exist", f"{bp}.filter.field_key", f"field '{fk}' does not exist in the field catalogue")
    cols = b.get("columns")
    if not isinstance(cols, list) or not (1 <= len(cols) <= 20):
        rep.err("schema", f"{bp}.columns", "1-20 columns required")
        return
    keys = set()
    for ci, c in enumerate(cols):
        cp = f"{bp}.columns[{ci}]"
        if not isinstance(c, dict):
            rep.err("schema", cp, "column must be an object")
            continue
        _keys(rep, cp, c, COL_KEYS, {"key", "header", "field"})
        k = c.get("key")
        if not (isinstance(k, str) and ID_RE.match(k)) or k in keys:
            rep.err("schema", f"{cp}.key", "column key must be unique lower_snake_case")
        keys.add(k)
        _txt(rep, f"{cp}.header", c.get("header"))
        kind = column_kind(src, c.get("field")) if isinstance(c.get("field"), str) else None
        if kind is None:
            rep.err("fields_exist", f"{cp}.field", f"'{c.get('field')}' is not a {src} attribute")
            continue
        for flag in ("money", "total"):
            if flag in c and not isinstance(c[flag], bool):
                rep.err("schema", f"{cp}.{flag}", "must be true/false")
        if c.get("total") and kind != "money":
            rep.err("formulas_compile", f"{cp}.total", "only money columns can be totalled")
        if c.get("money") and kind != "money":
            rep.err("schema", f"{cp}.money", "column is not a money attribute")
        if "lookup" in c and c["lookup"] not in lookups:
            rep.err("sources_resolve", f"{cp}.lookup", f"lookup '{c['lookup']}' is not defined")
    for s in b.get("sort") or []:
        if column_kind(src, s) is None:
            rep.err("fields_exist", f"{bp}.sort", f"cannot sort by unknown attribute '{s}'")


def _compile_check(rep: _Report, tpl: dict):
    """Render against an empty engagement and run the Excel formula checker on the output."""
    from taxai.workpapers import engine, inputs, verify, xlsx
    try:
        model = engine.build(tpl, inputs.empty_snapshot())
        art = xlsx.render(model, {"state": "draft"}, "http://localhost")
        result = verify.check(art.data, art.assertions, art.formula_cells)
    except Exception as e:  # any build failure is a compile failure of the template
        rep.err("formulas_compile", "$", f"template does not build: {e}")
        return
    for e in result["errors"]:
        rep.err("formulas_compile", e.get("cell", "$"), e["message"])


def _finish(rep: _Report) -> dict:
    checks = {c: c not in rep.failed for c in ("schema", "sandbox", "fields_exist", "formulas_compile", "sources_resolve")}
    return {"ok": not rep.errors, "checks": checks, "errors": rep.errors, "warnings": rep.warnings}
