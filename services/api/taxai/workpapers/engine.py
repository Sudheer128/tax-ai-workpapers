"""Template DSL + input snapshot -> workbook Model (deterministic, integer paise only)."""
from __future__ import annotations

from taxai.workpapers import ENGINE_VERSION
from taxai.workpapers.dsl import column_kind, parse_formula
from taxai.workpapers.model import Bin, Cell, Fn, Model, ModelError, Neg, Num, Ref, Rng, Sheet, dt, formula, integer, \
    money, text

REGULATIONS = {"ITA1961": "Income-tax Act, 1961", "ITA2025": "Income-tax Act, 2025"}


def tax_year_label(fy: str, tax_law: str) -> str:
    if tax_law == "ITA2025":
        return f"Tax year {fy}"
    try:
        start = int(fy[:4])
        ay = f"{start + 1}-{(start + 2) % 100:02d}"
        return f"Financial year {fy} (Assessment year {ay})"
    except ValueError:
        return f"Financial year {fy}"


def rupees(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    p = abs(paise)
    whole, frac = divmod(p, 100)
    s = str(whole)
    if len(s) > 3:  # Indian digit grouping 1,23,45,678.90
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups + [tail])
    return f"{sign}₹{s}.{frac:02d}"


def base_meta(snap: dict, title: str, code: str, version: str) -> dict:
    e = snap["engagement"]
    return {
        "title": title, "template_code": code, "template_version": version, "engine_version": ENGINE_VERSION,
        "client": e.get("client_name", ""), "engagement": e["name"], "engagement_id": e["id"],
        "financial_year": e["financial_year"], "tax_law": e["tax_law"],
        "tax_year_label": tax_year_label(e["financial_year"], e["tax_law"]),
        "regulation": REGULATIONS.get(e["tax_law"], e["tax_law"]),
        "rule_packs": sorted({r["rule_pack"] for r in snap["recon_runs"]}),
    }


class Builder:
    """Shared helpers for DSL templates and code-defined packs (consolidation)."""

    def __init__(self, snap: dict, meta: dict):
        self.snap = snap
        self.model = Model(meta=meta)
        self.txn_by_id = {t["id"]: t for t in snap["transactions"]}
        self.field_by_id = {f["id"]: f for f in snap["fields"]}

    # ---- evidence
    def link(self, ref_type: str, row: dict) -> tuple[str, str]:
        key = f"{ref_type}:{row['id']}"
        if key not in self.model.ref_index:
            snippet = row.get("snippet") if ref_type == "field" else row.get("description")
            self.model.ref_index[key] = {
                "ref_type": ref_type, "ref_id": row["id"], "document_id": row.get("document_id"),
                "document": row.get("document"), "page_no": row.get("page_no"), "bbox": row.get("bbox"),
                "snippet": snippet, "parser_version": row.get("parser_version"),
            }
        return (ref_type, row["id"])

    def link_info(self, ref_type: str, ref_id: str, info: dict) -> tuple[str, str]:
        key = f"{ref_type}:{ref_id}"
        self.model.ref_index.setdefault(key, {"ref_type": ref_type, "ref_id": ref_id, **info})
        return (ref_type, ref_id)

    # ---- generic blocks
    def exceptions_block(self, sh: Sheet, bid: str, title: str, flt: dict | None = None) -> None:
        flt = flt or {}
        rows = [x for x in self.snap["exceptions"] if _match(x, flt)]
        sh.add(text(title or "Exceptions", "title"))
        sh.add(*[text(h, "header") for h in ("Key", "Reconciliation", "Type", "Severity", "Status",
                                              "Disposition / reason", "Amount (₹)", "Evidence", "Resolved by")])
        if not rows:
            sh.add(text("(no exceptions)"))
        for x in rows:
            tid = x.get("left_txn_id") if x.get("left_txn_id") in self.txn_by_id else x.get("right_txn_id")
            t = self.txn_by_id.get(tid)
            if t is not None:
                amt = money(x["amount_paise"], self.link("transaction", t), basis=f"exception amount ({x['kind']})")
                ev = text(f"{t['document']} p.{t.get('page_no') or '?'}: {t.get('description') or ''}"[:200])
            else:
                amt = text(rupees(x["amount_paise"]) + " (engine-computed, no source row)")
                ev = text("no linked transaction")
            disp = " / ".join(v for v in (x.get("disposition"), x.get("reason")) if v)
            style = "warn" if x["status"] == "open" and x["severity"] in ("critical", "high") else ""
            sh.add(text(x["stable_key"][:16]), text(x.get("recon_kind")), text(x["kind"]), text(x["severity"], style),
                   text(x["status"], style), text(disp), amt, ev, text(x.get("resolved_by") or ""))
        sh.blank()

    def sources_block(self, sh: Sheet, title: str) -> None:
        sh.add(text(title or "Documents", "title"))
        sh.add(*[text(h, "header") for h in ("Document", "Type", "Pages", "Status", "SHA-256")])
        if not self.snap["documents"]:
            sh.add(text("(no documents)"))
        for d in self.snap["documents"]:
            sh.add(text(d["name"]), text(d.get("doc_type") or "unknown"), text(d.get("page_count") or ""),
                   text(d["status"]), text(d["sha256"][:16]))
        sh.blank()

    def notes_block(self, sh: Sheet, title: str) -> None:
        sh.add(text(title or "Notes", "title"))
        sh.add(text("Title", "header"), text("Note", "header"), text("Status", "header"))
        if not self.snap["notes"]:
            sh.add(text("(no notes)"))
        for n in self.snap["notes"]:
            st = "STALE: carried forward from prior year, verify" if n["stale"] else "current"
            sh.add(text(n["title"]), text(n["body"]), text(st, "stale" if n["stale"] else ""))
        sh.blank()

    def rollforward_sheet(self) -> None:
        items = self.snap.get("rollforward") or []
        if not items:
            return
        sh = Sheet("Roll-forward", "Carried forward from the prior engagement")
        self.model.sheets.append(sh)
        sh.add(text("Prior-year drafts are STALE until verified against current-year values", "warn"))
        sh.blank()
        for it in items:
            p = it["payload"]
            status = "STALE: verify" if it["stale"] else "verified"
            st = "stale" if it["stale"] else "ok"
            if it["kind"] == "template":
                sh.add(text("Template"), text(f"{p.get('template_code')} v{p.get('template_version')}"), text(status, st))
            elif it["kind"] == "account_mapping":
                sh.add(text("Account mapping"), text(f"{p.get('source_kind')}: '{p.get('match')}' -> {p.get('account_code')}"),
                       text(status, st))
            elif it["kind"] == "schedule":
                sh.add(text("Schedule", "title"), text(f"{p.get('title')} ({p.get('template_code')})"), text(status, st))
                sh.add(text("Item", "header"), text("Prior-year value (₹)", "header"), text("Current year (₹)", "header"))
                for col in p.get("columns", []):
                    first = last = None
                    for i, r in enumerate(p.get("rows", [])):
                        v = (r.get("values") or {}).get(col["key"])
                        if v is None or not r.get("ref"):
                            continue
                        ref = self.link_info(r["ref"][0], r["ref"][1], r.get("evidence") or {})
                        name = f"rf.{it['id']}.{col['key']}.{i}"
                        first = first or name
                        last = name
                        sh.add(text(r.get("label") or ""), money(v, ref, name=name, basis="prior-year value"))
                    cur = (it.get("current") or {}).get("totals", {}).get(col["key"])
                    cur_cell = text("" if cur is None else rupees(cur["paise"] if isinstance(cur, dict) else cur))
                    if first:
                        node = Fn("SUM", (Rng(first, last),))
                        sh.add(text(f"Prior-year total: {col['header']}", "subtotal"),
                               formula(node, style="subtotal"),
                               cur_cell)
                sh.blank()


def _vals(v):
    return v if isinstance(v, list) else [v]


def _match(row: dict, flt: dict) -> bool:
    for k, v in (flt or {}).items():
        if row.get(k) not in _vals(v):
            return False
    return True


def txn_value(t: dict, fld: str):
    if fld == "debit_paise":
        return t["amount_paise"] if t["direction"] == "dr" else None
    if fld == "credit_paise":
        return t["amount_paise"] if t["direction"] == "cr" else None
    if fld == "signed_paise":
        return t["amount_paise"] if t["direction"] == "cr" else -t["amount_paise"]
    if fld.startswith("extra."):
        return (t.get("extra") or {}).get(fld[6:])
    return t.get(fld)


def eval_names(ast, values: dict[str, int]) -> int:
    if isinstance(ast, Num):
        return ast.v
    if isinstance(ast, Ref):
        if ast.name not in values:
            raise ModelError(f"unresolved reference {ast.name}")
        return values[ast.name]
    if isinstance(ast, Neg):
        return -eval_names(ast.x, values)
    if isinstance(ast, Bin):
        a, b = eval_names(ast.l, values), eval_names(ast.r, values)
        return a + b if ast.op == "+" else a - b if ast.op == "-" else a * b
    if isinstance(ast, Fn):
        vals = [eval_names(x, values) for x in ast.args]
        if ast.name == "SUM":
            return sum(vals)
        if ast.name == "ABS":
            return abs(vals[0])
        return min(vals) if ast.name == "MIN" else max(vals)
    raise ModelError(f"bad node {ast!r}")


class DslBuilder(Builder):
    def __init__(self, tpl: dict, snap: dict):
        super().__init__(snap, base_meta(snap, tpl["name"], tpl["code"], tpl["version"]))
        self.tpl = tpl
        self.law = snap["engagement"]["tax_law"]
        self.values: dict[str, int] = {}
        self.sched_rows: dict[str, list[dict]] = {}

    def rows_for(self, b: dict) -> list[dict]:
        if b["id"] in self.sched_rows:
            return self.sched_rows[b["id"]]
        src = self.snap["transactions"] if b["source"] == "transactions" else self.snap["fields"]
        rows = [r for r in src if _match(r, b.get("filter") or {})]
        for key in reversed(b.get("sort") or []):
            def sort_key(r, k=key):
                v = txn_value(r, k) if b["source"] == "transactions" else r.get(k)
                return (v is None, v if v is not None else "")
            rows.sort(key=sort_key)
        self.sched_rows[b["id"]] = rows
        return rows

    def value_of(self, b: dict, r: dict, fld: str):
        return txn_value(r, fld) if b["source"] == "transactions" else r.get(fld)

    def compute_values(self) -> None:
        formulas = {}
        for sh in self.tpl["sheets"]:
            for b in sh["blocks"]:
                if b["type"] == "schedule":
                    for c in b["columns"]:
                        if c.get("total"):
                            self.values[f"{b['id']}.total.{c['key']}"] = sum(
                                v for r in self.rows_for(b) if isinstance(v := self.value_of(b, r, c["field"]), int))
                elif b["type"] in ("summary", "tieout"):
                    for r in b["rows"]:
                        formulas[r["id"]] = parse_formula(r["formula"])
        pending = set(formulas)

        def resolve(n, stack=()):
            if n in self.values:
                return self.values[n]
            if n in stack:
                raise ModelError("circular reference")
            from taxai.workpapers.model import refs_of
            for dep in refs_of(formulas[n]):
                if dep in formulas:
                    resolve(dep, stack + (n,))
            self.values[n] = eval_names(formulas[n], self.values)
            pending.discard(n)
            return self.values[n]

        for n in list(formulas):
            resolve(n)

    def build(self) -> Model:
        self.compute_values()
        for sh_def in self.tpl["sheets"]:
            sh = Sheet(sh_def["name"], sh_def.get("title") or "")
            self.model.sheets.append(sh)
            for b in sh_def["blocks"]:
                getattr(self, f"block_{b['type']}")(sh, b)
        self.rollforward_sheet()
        self.model.finalize()
        return self.model

    def block_schedule(self, sh: Sheet, b: dict) -> None:
        rows = self.rows_for(b)
        cols = b["columns"]
        ref_type = "transaction" if b["source"] == "transactions" else "field"
        lookups = self.tpl.get("lookups") or {}
        sh.add(text(b.get("title") or b["id"], "title"))
        sh.add(*[text(c["header"], "header") for c in cols])
        first_row = len(sh.rows)
        if not rows:
            sh.add(text("(no rows)"))
        for r in rows:
            cells = []
            for c in cols:
                v = self.value_of(b, r, c["field"])
                kind = column_kind(b["source"], c["field"])
                if "lookup" in c:
                    table = lookups[c["lookup"]].get(self.law) or lookups[c["lookup"]].get("*") or {}
                    cells.append(text(table.get(str(v), v if v is not None else "")))
                elif kind == "money":
                    cells.append(money(v if isinstance(v, int) else None, self.link(ref_type, r), basis=c["field"]))
                elif kind == "date":
                    cells.append(dt(v))
                elif kind == "int":
                    cells.append(integer(v, self.link(ref_type, r)))
                elif c["field"] == "confidence" and isinstance(v, (int, float)):
                    cells.append(text(f"{round(v * 100)}%"))
                elif isinstance(v, bool):
                    cells.append(text("yes" if v else "no"))
                else:
                    cells.append(text(v))
            sh.add(*cells)
        last_row = len(sh.rows) - 1
        if any(c.get("total") for c in cols):
            total = []
            for ci, c in enumerate(cols):
                name = f"{b['id']}.total.{c['key']}"
                if c.get("total"):
                    if rows:
                        a, z = f"{name}#first", f"{name}#last"
                        sh.rows[first_row][ci].name = a
                        if last_row != first_row:
                            sh.rows[last_row][ci].name = z
                        else:
                            z = a
                        node = Fn("SUM", (Rng(a, z),))
                    else:
                        node = Num(0)
                    total.append(formula(node, expected=self.values[name], name=name, style="total"))
                elif ci == 0:
                    total.append(text("Total", "total"))
                else:
                    total.append(Cell("blank", style="total"))
            sh.add(*total)
        sh.blank()

    def _summary_rows(self, sh: Sheet, b: dict) -> None:
        sh.add(text(b.get("title") or b["id"], "title"))
        sh.add(text("Item", "header"), text("Amount (₹)", "header"), text("Note", "header"))
        for r in b["rows"]:
            ast = parse_formula(r["formula"])
            sh.add(text(r["label"]), formula(ast, expected=self.values[r["id"]], name=r["id"], style="total"),
                   text(r.get("note") or ""))

    def block_summary(self, sh: Sheet, b: dict) -> None:
        self._summary_rows(sh, b)
        sh.blank()

    def block_tieout(self, sh: Sheet, b: dict) -> None:
        self._summary_rows(sh, b)
        diff = self.values[b["difference"]]
        tol = b.get("tolerance_paise", 0)
        if abs(diff) <= tol:
            sh.add(text("Result", "header"), text(f"Ties (difference {rupees(diff)}, tolerance {rupees(tol)})", "ok"))
        else:
            sh.add(text("Result", "header"),
                   text(f"Does NOT tie: difference {rupees(diff)} exceeds tolerance {rupees(tol)}; "
                        f"see the exceptions list for reconciling items", "warn"))
        sh.blank()

    def block_exceptions(self, sh: Sheet, b: dict) -> None:
        self.exceptions_block(sh, b["id"], b.get("title"), b.get("filter"))

    def block_sources(self, sh: Sheet, b: dict) -> None:
        self.sources_block(sh, b.get("title"))

    def block_notes(self, sh: Sheet, b: dict) -> None:
        self.notes_block(sh, b.get("title"))


def build(tpl: dict, snap: dict) -> Model:
    return DslBuilder(tpl, snap).build()


def model_summary(model: Model) -> dict:
    """JSON view used by the schedules endpoint and previews (values in paise)."""
    out = []
    for sh in model.sheets:
        rows = []
        for row in sh.rows:
            if not row:
                continue
            rows.append([{"kind": c.kind, "value": c.expected if c.kind == "formula" else
                          (c.value.isoformat() if hasattr(c.value, "isoformat") else c.value),
                          **({"ref": {"type": c.ref[0], "id": c.ref[1]}} if c.ref else {}),
                          **({"name": c.name} if c.name and "#" not in c.name else {}),
                          **({"style": c.style} if c.style else {})} for c in row])
        out.append({"name": sh.name, "title": sh.title, "rows": rows})
    return {"meta": model.meta, "sheets": out}
