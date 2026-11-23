"""Consolidated entity / branch workpapers (F-030).

Per-entity ledger schedules (every figure linked to its evidence), intercompany elimination rows
(each elimination is a formula pointing at the eliminated source cell, so it is traceable), a
consolidation grid (entity columns + eliminations = consolidated, all formulas), and an
intercompany-differences sheet that explains every pair that could not be eliminated.
"""
from __future__ import annotations

import re
from datetime import date

from taxai.workpapers.engine import Builder, base_meta, rupees
from taxai.workpapers.model import Bin, Fn, Model, ModelError, Neg, Num, Ref, Rng, Sheet, dt, formula, integer, money, text

CODE, VERSION = "consolidation", "1.0.0"
UNCODED = "(uncoded)"


def _norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def signed(t: dict) -> int:
    """Ledger convention: debit positive, credit negative."""
    return t["amount_paise"] if t["direction"] == "dr" else -t["amount_paise"]


def _sheet_name(i: int, name: str) -> str:
    return re.sub(r"[\[\]:*?/\\']", "", f"E{i + 1} {name}")[:28].strip()


def ordered_entities(entities: list[dict], wanted: list[str] | None) -> list[dict]:
    ents = [e for e in entities if not wanted or e["id"] in wanted]
    ids = {e["id"] for e in ents}
    kids: dict[str | None, list[dict]] = {}
    for e in ents:
        parent = e["parent_id"] if e["parent_id"] in ids else None
        kids.setdefault(parent, []).append(e)
    out, depth = [], {}

    def walk(pid, d):
        for e in sorted(kids.get(pid, []), key=lambda x: (x["kind"] != "primary", x["name"])):
            depth[e["id"]] = d
            out.append(e)
            walk(e["id"], d + 1)
    walk(None, 0)
    for e in out:
        e["_depth"] = depth[e["id"]]
    return out


def analyse(params: dict, snap: dict) -> dict:
    """Deterministic intercompany analysis -> eliminations, differences, per-entity rows."""
    ents = ordered_entities([dict(e) for e in snap["entities"]], params.get("entity_ids"))
    if len(ents) < 1:
        raise ModelError("no entities to consolidate")
    primary = next((e for e in ents if e["kind"] == "primary"), ents[0])
    eid_set = {e["id"] for e in ents}
    kind = params.get("source_kind") or "ledger"
    txns = []
    for t in snap["transactions"]:
        if t["source_kind"] != kind:
            continue
        ent = t["entity_id"] if t["entity_id"] in eid_set else (primary["id"] if not t["entity_id"] else None)
        if ent is None:
            continue
        txns.append({**t, "_entity": ent})
    by_id = {t["id"]: t for t in txns}

    def refers_to(t: dict, e: dict) -> bool:
        tid = (t.get("tax_id") or "").upper()
        if tid and tid in {(e.get(k) or "").upper() for k in ("pan", "gstin", "tan")} - {""}:
            return True
        cp, nm = _norm(t.get("counterparty")), _norm(e["name"])
        return bool(cp and nm and (cp == nm or nm in cp))

    ent_by_id = {e["id"]: e for e in ents}

    def ic_target(t: dict) -> str | None:
        for e in ents:
            if e["id"] != t["_entity"] and refers_to(t, e):
                return e["id"]
        return None

    used: set[str] = set()
    pairs, differences = [], []
    for m in params.get("intercompany") or []:
        a, b = by_id.get(str(m.get("left_txn_id"))), by_id.get(str(m.get("right_txn_id")))
        if not a or not b or a["_entity"] == b["_entity"] or a["id"] in used or b["id"] in used:
            raise ModelError("manual intercompany pair must name two unused in-scope transactions of different entities")
        used |= {a["id"], b["id"]}
        if signed(a) + signed(b) == 0:
            pairs.append({"a": a, "b": b, "basis": "manual", "note": m.get("note") or ""})
        else:
            differences.append({"a": a, "b": b, "basis": "manual", "note": m.get("note") or ""})
    window = int(params.get("date_window_days", 7))
    if params.get("auto_match", True):
        ic = sorted((t for t in txns if t["id"] not in used and ic_target(t)),
                    key=lambda t: ([e["id"] for e in ents].index(t["_entity"]), t["txn_date"] or "", t["row_index"]))
        for a in ic:
            if a["id"] in used:
                continue
            target = ic_target(a)
            cands = [b for b in txns if b["id"] not in used and b["id"] != a["id"] and b["_entity"] == target
                     and refers_to(b, ent_by_id[a["_entity"]]) and b["direction"] != a["direction"]]
            exact = [b for b in cands if b["amount_paise"] == a["amount_paise"] and _days(a, b) <= window]
            if exact:
                b = min(exact, key=lambda b: (_days(a, b), b["row_index"], b["id"]))
                used |= {a["id"], b["id"]}
                pairs.append({"a": a, "b": b, "basis": "auto", "note": ""})
            elif cands:
                b = min(cands, key=lambda b: (abs(b["amount_paise"] - a["amount_paise"]), _days(a, b), b["id"]))
                used |= {a["id"], b["id"]}
                differences.append({"a": a, "b": b, "basis": "auto", "note": ""})
        for a in ic:
            if a["id"] not in used:
                used.add(a["id"])
                differences.append({"a": a, "b": None, "basis": "auto", "note": "", "target": ic_target(a)})
    return {"entities": ents, "txns": txns, "pairs": pairs, "differences": differences, "ent_by_id": ent_by_id}


def _days(a: dict, b: dict) -> int:
    if not a.get("txn_date") or not b.get("txn_date"):
        return 0
    return abs((date.fromisoformat(a["txn_date"]) - date.fromisoformat(b["txn_date"])).days)


def _acct(t: dict) -> str:
    return t.get("account_code") or UNCODED


def build(params: dict, snap: dict) -> Model:
    an = analyse(params, snap)
    ents, txns = an["entities"], an["txns"]
    b = Builder(snap, base_meta(snap, "Consolidated workpaper: entities, eliminations and differences", CODE, VERSION))
    m = b.model
    idx = {e["id"]: i for i, e in enumerate(ents)}
    summary = Sheet("Consolidation summary", "Group structure and consolidated result")
    m.sheets.append(summary)
    ent_sheets = []
    acct_totals: dict[tuple[int, str], int] = {}
    accounts: set[str] = set()
    # ---- per-entity schedules
    for i, e in enumerate(ents):
        sh = Sheet(_sheet_name(i, e["name"]), f"{e['name']} ({e['kind']})")
        ent_sheets.append(sh)
        rows = sorted((t for t in txns if t["_entity"] == e["id"]),
                      key=lambda t: (_acct(t), t["txn_date"] or "", t["row_index"], t["id"]))
        sh.add(text(f"{e['name']}: {snap['engagement'].get('financial_year')} ledger", "title"))
        sh.add(*[text(h, "header") for h in ("Account", "Date", "Description", "Counterparty", "Net, Dr+ / Cr- (₹)", "Page")])
        subtotal_names = []
        expected_total = 0
        for acct in sorted({_acct(t) for t in rows}):
            group = [t for t in rows if _acct(t) == acct]
            accounts.add(acct)
            first = last = None
            for t in group:
                name = f"txn.{t['id']}"
                first = first or name
                last = name
                ref = b.link("transaction", t)
                sh.add(text(acct), dt(t["txn_date"]), text(t["description"]), text(t.get("counterparty") or ""),
                       money(signed(t), ref, name=name, basis="signed amount (dr +, cr -)"), integer(t.get("page_no"), ref))
            v = sum(signed(t) for t in group)
            acct_totals[(i, acct)] = v
            expected_total += v
            sname = f"ent.{i}.acct.{acct}"
            subtotal_names.append(sname)
            sh.add(text(f"Subtotal {acct}", "subtotal"), text(""), text(""), text(""),
                   formula(Fn("SUM", (Rng(first, last),)), expected=v, name=sname, style="subtotal"))
        if not rows:
            sh.add(text("(no transactions for this entity)"))
        sh.add(text("Entity total", "total"), text(""), text(""), text(""),
               formula(Fn("SUM", tuple(Ref(n) for n in subtotal_names)) if subtotal_names else Num(0),
                       expected=expected_total, name=f"ent.{i}.total", style="total"))
    m.sheets.extend(ent_sheets)
    # ---- eliminations
    elim = Sheet("Eliminations", "Intercompany eliminations (each line reverses a linked source entry)")
    m.sheets.append(elim)
    elim.add(text("Elimination entries", "title"))
    elim.add(*[text(h, "header") for h in ("Entry", "Entity", "Account", "Description", "Elimination (₹)", "Basis")])
    lines = []
    for n, p in enumerate(an["pairs"], start=1):
        for t in (p["a"], p["b"]):
            lines.append((n, t, p))
    lines.sort(key=lambda x: (_acct(x[1]), x[0], idx[x[1]["_entity"]]))
    elim_totals: dict[str, int] = {}
    elim_sub_names = []
    for acct in sorted({_acct(t) for _, t, _ in lines}):
        group = [x for x in lines if _acct(x[1]) == acct]
        first = last = None
        for n, t, p in group:
            name = f"elim.line.{t['id']}"
            first = first or name
            last = name
            other = p["b"] if t is p["a"] else p["a"]
            elim.add(text(f"IC-{n}"), text(an["ent_by_id"][t["_entity"]]["name"]), text(acct), text(t["description"]),
                     formula(Neg(Ref(f"txn.{t['id']}")), expected=-signed(t), name=name,
                             ref=b.link("transaction", t)),
                     text(f"{p['basis']} match with {an['ent_by_id'][other['_entity']]['name']} "
                          f"({rupees(other['amount_paise'])} {other['direction']}) {p['note']}".strip()))
        v = -sum(signed(t) for _, t, _ in group)
        elim_totals[acct] = v
        sname = f"elim.acct.{acct}"
        elim_sub_names.append(sname)
        elim.add(text(f"Subtotal {acct}", "subtotal"), text(""), text(""), text(""),
                 formula(Fn("SUM", (Rng(first, last),)), expected=v, name=sname, style="subtotal"))
    if not lines:
        elim.add(text("(no intercompany pairs eliminated)"))
    elim.add(text("Total eliminations (balanced entries net to nil)", "total"), text(""), text(""), text(""),
             formula(Fn("SUM", tuple(Ref(n) for n in elim_sub_names)) if elim_sub_names else Num(0),
                     expected=sum(elim_totals.values()), name="elim.total", style="total"))
    # ---- consolidation grid
    grid = Sheet("Consolidation", "Entity columns + eliminations = consolidated")
    m.sheets.append(grid)
    grid.add(text("Consolidated balances by account (Dr+ / Cr-)", "title"))
    grid.add(*[text(h, "header") for h in ["Account"] + [e["name"] for e in ents] + ["Eliminations", "Consolidated"]])
    accts = sorted(accounts)
    ncol = len(ents) + 2
    col_sums = [0] * ncol
    for acct in accts:
        cells = [text(acct)]
        refs = []
        cons = 0
        for i in range(len(ents)):
            v = acct_totals.get((i, acct), 0)
            name = f"cons.{acct}.c{i}"
            node = Ref(f"ent.{i}.acct.{acct}") if (i, acct) in acct_totals else Num(0)
            cells.append(formula(node, expected=v, name=name))
            refs.append(Ref(name))
            cons += v
            col_sums[i] += v
        ev = elim_totals.get(acct, 0)
        cells.append(formula(Ref(f"elim.acct.{acct}") if acct in elim_totals else Num(0), expected=ev,
                             name=f"cons.{acct}.c{len(ents)}"))
        refs.append(Ref(f"cons.{acct}.c{len(ents)}"))
        cons += ev
        col_sums[len(ents)] += ev
        col_sums[len(ents) + 1] += cons
        cells.append(formula(Fn("SUM", tuple(refs)), expected=cons, name=f"cons.{acct}.c{len(ents) + 1}", style="total"))
        grid.add(*cells)
    if not accts:
        grid.add(text("(no balances)"))
    tot = [text("Total", "total")]
    for c in range(ncol):
        node = Fn("SUM", (Rng(f"cons.{accts[0]}.c{c}", f"cons.{accts[-1]}.c{c}"),)) if accts else Num(0)
        tot.append(formula(node, expected=col_sums[c], name=f"cons.total.c{c}", style="total"))
    grid.add(*tot)
    # ---- differences
    diff = Sheet("IC differences", "Intercompany items not eliminated, with explanations")
    m.sheets.append(diff)
    diff.add(text("Intercompany differences", "title"))
    diff.add(*[text(h, "header") for h in ("Entity", "Entry (₹)", "Counterparty entity", "Counter-entry (₹)",
                                           "Difference left in consolidation (₹)", "Explanation")])
    diff_names = []
    diff_rows = []
    for k, d in enumerate(an["differences"]):
        a, bb = d["a"], d["b"]
        ea = an["ent_by_id"][a["_entity"]]["name"]
        name = f"diff.{k}"
        diff_names.append(name)
        if bb is not None:
            eb = an["ent_by_id"][bb["_entity"]]["name"]
            v = signed(a) + signed(bb)
            expl = (f"{ea} recorded {rupees(a['amount_paise'])} ({a['direction']}) on {a['txn_date']}; {eb} recorded "
                    f"{rupees(bb['amount_paise'])} ({bb['direction']}) on {bb['txn_date']}. Net difference {rupees(v)} "
                    f"is not eliminated; explain as timing, recording error or disputed amount. {d['note']}").strip()
            diff.add(text(ea), formula(Ref(f"txn.{a['id']}"), expected=signed(a), ref=b.link("transaction", a)),
                     text(eb), formula(Ref(f"txn.{bb['id']}"), expected=signed(bb), ref=b.link("transaction", bb)),
                     formula(Bin("+", Ref(f"txn.{a['id']}"), Ref(f"txn.{bb['id']}")), expected=v, name=name, style="warn"),
                     text(expl))
        else:
            target = an["ent_by_id"].get(d.get("target") or "", {}).get("name", "group entity")
            v = signed(a)
            expl = (f"{ea} recorded {rupees(a['amount_paise'])} ({a['direction']}) with {target} on {a['txn_date']}, "
                    f"but {target} has no matching entry; the full amount remains in consolidation.")
            diff.add(text(ea), formula(Ref(f"txn.{a['id']}"), expected=v, ref=b.link("transaction", a)),
                     text(target), text("(none)"), formula(Ref(f"txn.{a['id']}"), expected=v, name=name, style="warn"),
                     text(expl))
        diff_rows.append({"entity": ea, "difference_paise": v, "explanation": expl,
                          "txn_ids": [a["id"]] + ([bb["id"]] if bb else [])})
    if not an["differences"]:
        diff.add(text("(no intercompany differences)"))
    diff.add(text("Total differences", "total"), text(""), text(""), text(""),
             formula(Fn("SUM", tuple(Ref(n) for n in diff_names)) if diff_names else Num(0),
                     expected=sum(r["difference_paise"] for r in diff_rows), name="diff.total", style="total"))
    # ---- summary sheet
    summary.add(text("Group structure", "title"))
    summary.add(text("Entity", "header"), text("Kind", "header"), text("Parent", "header"), text("PAN / GSTIN", "header"))
    for e in ents:
        parent = an["ent_by_id"].get(e["parent_id"] or "", {}).get("name", "")
        summary.add(text("    " * e["_depth"] + e["name"]), text(e["kind"]), text(parent),
                    text(" / ".join(x for x in (e.get("pan"), e.get("gstin")) if x)))
    summary.blank()
    summary.add(text("Consolidated result", "title"))
    summary.add(text("Item", "header"), text("Amount (₹)", "header"))
    summary.add(text("Sum of entity balances"), formula(Fn("SUM", tuple(Ref(f"ent.{i}.total") for i in range(len(ents)))),
                                                       expected=sum(col_sums[:len(ents)]), style="total"))
    summary.add(text("Eliminations"), formula(Ref("elim.total"), expected=col_sums[len(ents)], style="total"))
    summary.add(text("Consolidated balance"), formula(Ref(f"cons.total.c{len(ents) + 1}"), expected=col_sums[-1],
                                                      style="total"))
    summary.add(text("Intercompany differences not eliminated"),
                formula(Ref("diff.total"), expected=sum(r["difference_paise"] for r in diff_rows), style="total"))
    summary.add(text(f"{len(an['pairs'])} intercompany pair(s) eliminated; {len(an['differences'])} difference(s) "
                     f"explained on the 'IC differences' sheet."))
    summary.blank()
    exc = Sheet("Exceptions")
    m.sheets.append(exc)
    b.exceptions_block(exc, "cons_exc", "Reconciliation exceptions")
    b.sources_block(exc, "Documents relied on")
    b.rollforward_sheet()
    m.meta["summary"] = {
        "entities": [{"id": e["id"], "name": e["name"], "kind": e["kind"], "parent_id": e["parent_id"]} for e in ents],
        "eliminations": [{"entry": f"IC-{n}", "basis": p["basis"], "left_txn_id": p["a"]["id"], "right_txn_id": p["b"]["id"],
                          "amount_paise": p["a"]["amount_paise"]} for n, p in enumerate(an["pairs"], start=1)],
        "differences": diff_rows,
        "consolidated_total_paise": col_sums[-1],
    }
    m.finalize()
    return m

