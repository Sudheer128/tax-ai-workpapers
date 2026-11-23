"""F-017 / AI-10 tamper and anomaly hints: deterministic checks first, then simple statistics.

Every hint is informational. Wording is neutral ("does not recompute", "differs from"), always ends
with a request to verify against the source, and never asserts wrongdoing: `hint()` refuses any
message containing accusatory words, and the API returns a disclaimer with every list.
"""
import re
import statistics
from datetime import date

from taxai.docai.fields import FIELD_SPECS

DISCLAIMER = ("Informational hints only. These are automated consistency checks, not findings about any person; "
              "many have innocent explanations (re-exports, formatting, late entries). Verify against the source.")
_BANNED = re.compile(r"(?i)\b(fraud\w*|forg(ed|ery)|fake|counterfeit|manipulat\w*|criminal|illegal|cheat\w*|tamper(ed|ing)?)\b")
EDITING_PRODUCERS = ("ilovepdf", "smallpdf", "sejda", "pdfescape", "pdf-xchange", "foxit phantompdf", "nitro",
                     "pdfelement", "pdf candy", "sodapdf", "libreoffice draw")


def rupees(paise: int) -> str:
    sign = "-" if paise < 0 else ""
    r, p = divmod(abs(int(paise)), 100)
    s = str(r)
    if len(s) > 3:  # Indian digit grouping
        head, tail = s[:-3], s[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        s = f"{head},{tail}"
    return f"{sign}₹{s}.{p:02d}"


def hint(code: str, message: str, page_no=None, bbox=None, field_keys=None, **details) -> dict:
    if _BANNED.search(message):
        raise ValueError(f"anomaly wording must stay informational: {message!r}")
    return {"code": code, "severity": "info", "message": message, "page_no": page_no, "bbox": bbox,
            "field_keys": field_keys or [], "details": details}


# ---------------------------------------------------------------- transactions

def running_balance(txns: list[dict]) -> list[dict]:
    """txns: ordered rows with amount_paise, direction (dr|cr), balance_paise, row_index, page_no, bbox."""
    out = []
    rows = [t for t in txns if t.get("balance_paise") is not None]
    for prev, cur in zip(rows, rows[1:]):
        delta = cur["amount_paise"] if cur["direction"] == "cr" else -cur["amount_paise"]
        expected = prev["balance_paise"] + delta
        if expected != cur["balance_paise"]:
            out.append(hint("running_balance", f"Running balance does not recompute at row {cur['row_index'] + 1}: "
                            f"previous balance {rupees(prev['balance_paise'])} {'+' if delta >= 0 else '-'} "
                            f"{rupees(abs(delta))} gives {rupees(expected)}, but the statement shows "
                            f"{rupees(cur['balance_paise'])}. Please verify this row against the source.",
                            cur.get("page_no"), cur.get("bbox"), row_index=cur["row_index"],
                            expected_paise=expected, shown_paise=cur["balance_paise"]))
    return out


def date_order(txns: list[dict], period: dict | None = None) -> list[dict]:
    out = []
    dated = [t for t in txns if t.get("txn_date")]
    for prev, cur in zip(dated, dated[1:]):
        if cur["txn_date"] < prev["txn_date"]:
            out.append(hint("date_order", f"Row {cur['row_index'] + 1} is dated {cur['txn_date']:%d-%m-%Y}, earlier than "
                            f"the row before it ({prev['txn_date']:%d-%m-%Y}). Statements are normally in date order; "
                            "please verify.", cur.get("page_no"), cur.get("bbox"), row_index=cur["row_index"]))
    if period:
        s, e = date.fromisoformat(period["start"]), date.fromisoformat(period["end"])
        for t in dated:
            if not (s <= t["txn_date"] <= e):
                out.append(hint("date_outside_period", f"Row {t['row_index'] + 1} is dated {t['txn_date']:%d-%m-%Y}, "
                                f"outside the stated period {s:%d-%m-%Y} to {e:%d-%m-%Y}. Please verify.",
                                t.get("page_no"), t.get("bbox"), row_index=t["row_index"]))
    return out


def arithmetic(doc_type: str, fields: dict[str, dict], txns: list[dict]) -> list[dict]:
    """Totals that should add up. `fields` maps field_key -> {value_paise, page_no, bbox}."""
    out = []

    def v(k):
        f = fields.get(k)
        return None if not f else f.get("value_paise")

    if doc_type == "bank_statement" and v("opening_balance") is not None and v("closing_balance") is not None and txns:
        net = sum(t["amount_paise"] if t["direction"] == "cr" else -t["amount_paise"] for t in txns)
        expected = v("opening_balance") + net
        if expected != v("closing_balance"):
            f = fields["closing_balance"]
            out.append(hint("totals", f"Opening balance {rupees(v('opening_balance'))} plus the {len(txns)} listed "
                            f"transactions gives {rupees(expected)}, but the closing balance shows "
                            f"{rupees(v('closing_balance'))}. Pages or rows may be missing; please verify.",
                            f.get("page_no"), f.get("bbox"), ["opening_balance", "closing_balance"],
                            expected_paise=expected, shown_paise=v("closing_balance")))
    if doc_type == "invoice" and None not in (v("taxable_value"), v("tax_amount"), v("total_amount")):
        expected = v("taxable_value") + v("tax_amount")
        if abs(expected - v("total_amount")) > 100:  # round-off up to ₹1 is normal on invoices
            f = fields["total_amount"]
            out.append(hint("totals", f"Taxable value {rupees(v('taxable_value'))} plus tax {rupees(v('tax_amount'))} "
                            f"is {rupees(expected)}, but the invoice total shows {rupees(v('total_amount'))}. "
                            "Please verify.", f.get("page_no"), f.get("bbox"), ["total_amount"],
                            expected_paise=expected, shown_paise=v("total_amount")))
    if doc_type == "salary_slip" and None not in (v("gross_earnings"), v("total_deductions"), v("net_pay")):
        expected = v("gross_earnings") - v("total_deductions")
        if expected != v("net_pay"):
            f = fields["net_pay"]
            out.append(hint("totals", f"Gross earnings minus deductions is {rupees(expected)}, but net pay shows "
                            f"{rupees(v('net_pay'))}. Please verify.", f.get("page_no"), f.get("bbox"), ["net_pay"],
                            expected_paise=expected, shown_paise=v("net_pay")))
    if doc_type == "form16" and None not in (v("gross_salary"), v("tds_deducted")) and v("tds_deducted") > v("gross_salary"):
        f = fields["tds_deducted"]
        out.append(hint("totals", "Tax deducted is larger than gross salary, which is unusual. Please verify.",
                        f.get("page_no"), f.get("bbox"), ["tds_deducted", "gross_salary"]))
    return out


# ---------------------------------------------------------------- PDF structure

def pdf_structure(analysis: dict, period: dict | None = None) -> list[dict]:
    out = []
    if analysis.get("kind") != "pdf":
        return out
    meta = analysis.get("metadata") or {}
    if analysis.get("is_incremental"):
        out.append(hint("incremental_save", f"The PDF was saved {analysis.get('eof_count')} times (incremental updates), "
                        "so it was changed after it was first created. Often this is an annotation or signature; "
                        "please compare with a copy downloaded directly from the issuer.",
                        eof_count=analysis.get("eof_count")))
    producer = f"{meta.get('producer', '')} {meta.get('creator', '')}".lower()
    tool = next((t for t in EDITING_PRODUCERS if t in producer), None)
    if tool:
        out.append(hint("editing_tool", f"PDF metadata names an editing tool ({tool}). If this is meant to be an "
                        "original statement from the issuer, please obtain an issuer copy to compare.",
                        producer=meta.get("producer"), creator=meta.get("creator")))
    cd, md = _pdf_date(meta.get("creationDate")), _pdf_date(meta.get("modDate"))
    if cd and md and (md - cd).days >= 1:
        out.append(hint("modified_after_creation", f"PDF metadata shows it was modified on {md:%d-%m-%Y}, "
                        f"{(md - cd).days} day(s) after it was created ({cd:%d-%m-%Y}). Please verify this is the "
                        "issuer's final copy.", created=cd.isoformat(), modified=md.isoformat()))
    if period and cd and cd < date.fromisoformat(period["end"]):
        out.append(hint("created_before_period_end", f"PDF metadata says it was created on {cd:%d-%m-%Y}, before the "
                        f"statement period ends ({period['end']}). Please verify.", created=cd.isoformat()))
    return out


def _pdf_date(s: str | None) -> date | None:
    m = re.match(r"D?:?(\d{4})(\d{2})(\d{2})", s or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def font_consistency(analysis: dict) -> list[dict]:
    """Numbers on a page set in a different font from almost all other numbers on that page."""
    out = []
    for p in analysis.get("pages") or []:
        spans = [s for s in p.get("spans") or [] if re.search(r"\d", s["text"])]
        if len(spans) < 8:
            continue
        counts: dict[str, int] = {}
        for s in spans:
            counts[s["font"]] = counts.get(s["font"], 0) + 1
        major, n = max(counts.items(), key=lambda kv: kv[1])
        if n / len(spans) < 0.7:
            continue  # genuinely mixed typography; nothing stands out
        odd = [s for s in spans if s["font"] != major and counts[s["font"]] / len(spans) <= 0.1]
        if odd:
            s = odd[0]
            out.append(hint("font_inconsistency", f"On page {p['page_no']}, {len(odd)} number(s) (e.g. “{s['text'][:40]}”) "
                            f"use the font {s['font']} while {n} other numbers use {major}. This can come from "
                            "stamps or later edits; please compare with the issuer's copy.", p["page_no"], s["bbox"],
                            odd_font=s["font"], majority_font=major, examples=[o["text"][:40] for o in odd[:5]]))
    return out


# ---------------------------------------------------------------- statistics

def _robust_z(x: float, xs: list[float]) -> float | None:
    if len(xs) < 3:
        return None
    med = statistics.median(xs)
    mad = statistics.median([abs(v - med) for v in xs])
    if mad == 0:
        return None if x == med else float("inf")
    return 0.6745 * (x - med) / mad


def period_outliers(doc_type: str, fields: dict[str, dict], history: dict[str, list[tuple[str, int]]]) -> list[dict]:
    """Compare key amounts with the same type of document in other periods (same engagement or prior year).
    history: field_key -> [(label, value_paise)]"""
    out = []
    money = [s.key for s in FIELD_SPECS.get(doc_type, []) if s.data_type == "money"]
    for k in money:
        f = fields.get(k)
        if not f or f.get("value_paise") is None:
            continue
        others = history.get(k) or []
        z = _robust_z(f["value_paise"], [v for _, v in others])
        if z is not None and abs(z) > 3.5:
            med = int(statistics.median([v for _, v in others]))
            out.append(hint("period_outlier", f"{k.replace('_', ' ').capitalize()} of {rupees(f['value_paise'])} is far "
                            f"from the typical value of {rupees(med)} across {len(others)} other period(s). "
                            "Please confirm it is expected.", f.get("page_no"), f.get("bbox"), [k],
                            median_paise=med, compared=[lbl for lbl, _ in others][:12]))
    return out


def transaction_outliers(txns: list[dict]) -> list[dict]:
    amounts = [t["amount_paise"] for t in txns]
    if len(amounts) < 10:
        return []
    out = []
    for t in txns:
        z = _robust_z(t["amount_paise"], amounts)
        if z is not None and z > 6 and t["amount_paise"] >= 10 * statistics.median(amounts):
            out.append(hint("large_transaction", f"Row {t['row_index'] + 1} ({rupees(t['amount_paise'])}) is much larger "
                            "than the other transactions in this statement. Please confirm it is expected.",
                            t.get("page_no"), t.get("bbox"), row_index=t["row_index"]))
    return out[:10]
