"""Compare a ParseResult with synthetic ground truth (used by tests and the F-057 eval harness).

    compare(truth: dict, result: ParseResult) -> list[str]           # human-readable differences
    score(truth, result) -> {"fields": {...}, "transactions": {...}}  # precision / recall counts

Text values compare case- and whitespace-insensitively; money and dates compare exactly (paise / ISO date).
"""
from datetime import date

from taxai.parsers.base import ParseResult

TXN_KEYS = ("txn_date", "amount_paise", "direction", "balance_paise", "reference", "tax_paise", "section", "tax_id",
            "description", "counterparty")
EXTRA_KEYS = {"taxable_paise", "igst_paise", "cgst_paise", "sgst_paise", "tax_period", "processed_paise", "gain_paise",
              "cost_paise", "term"}
_EXTRA_ALIASES = {"processed_paise": "processed_paise", "gain_paise": "gain_paise", "cost_paise": "cost_paise"}


def _norm(v):
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str):
        return " ".join(v.split()).casefold()
    return v


def compare(truth, result: ParseResult) -> list[str]:
    t = getattr(truth, "truth", truth)
    errs = []
    for k, want in (t.get("fields") or {}).items():
        f = result.field(k)
        if f is None:
            errs.append(f"field {k}: missing (want {want!r})")
            continue
        got = f.value
        if _norm(got) != _norm(want):
            errs.append(f"field {k}: got {got!r}, want {want!r}")
    want_tx = t.get("transactions") or []
    got_tx = result.transactions
    if len(want_tx) != len(got_tx):
        errs.append(f"transactions: got {len(got_tx)}, want {len(want_tx)}")
    for w, g in zip(want_tx, got_tx):
        for k in TXN_KEYS:
            if k in w and w[k] is not None:
                gv = getattr(g, k)
                if _norm(gv) != _norm(w[k]):
                    errs.append(f"txn {w.get('row_index')} {k}: got {gv!r}, want {w[k]!r}")
        for k in EXTRA_KEYS & set(w):
            gv = g.extra.get(k)
            if w[k] is not None and _norm(gv) != _norm(w[k]):
                errs.append(f"txn {w.get('row_index')} extra.{k}: got {gv!r}, want {w[k]!r}")
    return errs


def score(truth, result: ParseResult) -> dict:
    t = getattr(truth, "truth", truth)
    fields = t.get("fields") or {}
    ok = sum(1 for k, v in fields.items() if result.field(k) is not None and _norm(result.field(k).value) == _norm(v))
    want_tx = t.get("transactions") or []
    tx_ok = 0
    for w, g in zip(want_tx, result.transactions):
        if all(_norm(getattr(g, k)) == _norm(w[k]) for k in ("txn_date", "amount_paise", "direction") if w.get(k) is not None):
            tx_ok += 1
    return {"fields": {"expected": len(fields), "correct": ok, "extracted": len(result.fields)},
            "transactions": {"expected": len(want_tx), "correct": tx_ok, "extracted": len(result.transactions)}}
