"""F-009 / AI-01 document classifier.

1. Rules: weighted keywords (title lines count double), filename hints, and table-layout signatures
   (e.g. a header row with Date + Withdrawal/Debit + Deposit/Credit + Balance).
2. Parser detect scores from `taxai.parsers.registry.detect` when that module is installed
   (combined by noisy-OR, since a format-specific parser match is strong independent evidence).
3. If confidence is still below ACCEPT, the gateway task "classify_document" is asked (JSON schema).
4. Never a silent guess: below ACCEPT the result is the explicit type "unknown" (needs review),
   with the best candidate kept for the reviewer. "other" is used only when the AI positively says so.
"""
import importlib
import logging
import math
import re

log = logging.getLogger("taxai.docai")

DOC_TYPES = ["bank_statement", "ledger", "form16", "ais", "tis", "form26as", "gstr2b", "purchase_register",
             "sales_register", "invoice", "salary_slip", "capital_gains", "rent_receipt", "investment_proof", "other"]
ACCEPT = 0.6
MAX_RULE_CONFIDENCE = 0.99  # 1.0 is reserved for a human-set type (core PATCH)

K = {
    "bank_statement": [("statement of account", 2.0), ("account statement", 2.0), ("bank statement", 2.0),
                       ("opening balance", 1.0), ("closing balance", 1.0), ("ifsc", 0.8), ("withdrawal", 0.6),
                       ("deposit", 0.5), ("narration", 0.6), ("cheque", 0.3), ("खाता विवरण", 2.0),
                       ("बैंक विवरण", 2.0), ("शेष", 0.4), ("வங்கி கணக்கு அறிக்கை", 2.0), ("બેંક સ્ટેટમેન્ટ", 2.0),
                       ("खाते उतारा", 2.0)],
    "ledger": [("ledger account", 2.0), ("general ledger", 2.0), ("ledger", 1.2), ("voucher", 0.8), ("vch", 0.6),
               ("particulars", 0.4), ("trial balance", 1.0)],
    "form16": [("form no. 16", 2.5), ("form 16", 2.5), ("form no.16", 2.5), ("section 203", 2.0),
               ("tan of the deductor", 1.0), ("part a", 0.4), ("part b", 0.4), ("salary", 0.3), ("employee", 0.3)],
    "ais": [("annual information statement", 3.0), ("information code", 1.0), ("sft", 0.4)],
    "tis": [("taxpayer information summary", 3.0)],
    "form26as": [("form 26as", 3.0), ("annual tax statement", 2.0), ("26as", 2.0), ("form 168", 2.5),
                 ("tds/tcs", 0.6)],
    "gstr2b": [("gstr-2b", 3.0), ("gstr 2b", 3.0), ("auto-drafted itc statement", 2.5), ("itc available", 1.0),
               ("gstin of supplier", 1.0)],
    "purchase_register": [("purchase register", 3.0), ("purchases register", 3.0), ("purchase book", 2.0)],
    "sales_register": [("sales register", 3.0), ("sales book", 2.0)],
    "invoice": [("tax invoice", 2.5), ("invoice no", 1.5), ("invoice number", 1.5), ("invoice date", 1.0),
                ("bill to", 0.8), ("hsn", 0.6), ("cgst", 0.4), ("sgst", 0.4), ("igst", 0.4), ("grand total", 0.5)],
    "salary_slip": [("salary slip", 3.0), ("payslip", 3.0), ("pay slip", 3.0), ("net pay", 1.5), ("earnings", 0.5),
                    ("deductions", 0.3), ("basic", 0.2), ("hra", 0.3)],
    "capital_gains": [("capital gains statement", 3.0), ("capital gain", 2.0), ("ltcg", 1.0), ("stcg", 1.0),
                      ("isin", 0.5), ("realised", 0.5)],
    "rent_receipt": [("rent receipt", 3.0), ("received with thanks", 1.0), ("landlord", 1.2), ("tenant", 0.6),
                     ("rent", 0.5)],
    "investment_proof": [("premium receipt", 2.0), ("investment proof", 2.5), ("section 80c", 1.5), ("80c", 0.6),
                         ("80d", 0.6), ("elss", 1.0), ("ppf", 1.0), ("life insurance", 1.0), ("policy number", 0.8)],
}
FILENAME_HINTS = [("26as", "form26as"), ("form16", "form16"), ("form-16", "form16"), ("ais", "ais"), ("tis", "tis"),
                  ("gstr2b", "gstr2b"), ("statement", "bank_statement"), ("invoice", "invoice"),
                  ("payslip", "salary_slip"), ("salary", "salary_slip"), ("ledger", "ledger"), ("rent", "rent_receipt"),
                  ("purchase", "purchase_register"), ("sales", "sales_register"), ("capital", "capital_gains")]
LAYOUTS = {
    "bank_statement": [{"date"}, {"withdrawal", "debit", "dr"}, {"deposit", "credit", "cr"}, {"balance"}],
    "ledger": [{"date"}, {"particulars"}, {"vch", "voucher"}, {"debit", "dr"}, {"credit", "cr"}],
    "purchase_register": [{"invoice", "bill"}, {"supplier", "party", "vendor"}, {"gstin"}, {"taxable"}],
    "sales_register": [{"invoice", "bill"}, {"customer", "buyer", "party"}, {"gstin"}, {"taxable"}],
}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower())


def _has(text: str, kw: str) -> bool:
    if kw.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])", text) is not None
    return kw in text


def rule_scores(text: str, filename: str = "") -> dict[str, float]:
    t = _norm(text)[:60000]
    head = _norm("\n".join((text or "").splitlines()[:12]))
    weights: dict[str, float] = {}
    for dt, kws in K.items():
        w = 0.0
        for kw, kwt in kws:
            if _has(t, kw):
                w += kwt * (2.0 if _has(head, kw) and kwt >= 1.5 else 1.0)
        weights[dt] = w
    base = (filename or "").lower().rsplit(".", 1)[0]
    tokens = set(re.split(r"[^a-z0-9]+", base))
    for hint, dt in FILENAME_HINTS:
        if hint in tokens or (len(hint) > 3 and hint in base):
            weights[dt] = weights.get(dt, 0) + 0.8
    for dt, cols in LAYOUTS.items():
        for line in (text or "").splitlines()[:400]:
            toks = set(re.findall(r"[a-z]+", line.lower()))
            if all(toks & alt for alt in cols):
                weights[dt] = weights.get(dt, 0) + 1.5
                break
    return {dt: round(1 - math.exp(-0.8 * w), 4) for dt, w in weights.items() if w > 0}


def parser_scores(filename: str, mime: str, data: bytes, pages: list) -> dict[str, float]:
    try:
        reg = importlib.import_module("taxai.parsers.registry")
    except ImportError:
        return {}
    try:
        out = {}
        for dt, score in reg.detect(filename, mime, data, pages) or []:
            if dt in DOC_TYPES:
                out[dt] = max(out.get(dt, 0.0), max(0.0, min(1.0, float(score))))
        return out
    except Exception as e:  # a parser bug must not stop classification
        log.warning("parser detect failed: %s", e)
        return {}


def combine(rules: dict, parsers: dict) -> dict[str, float]:
    out = {}
    for dt in set(rules) | set(parsers):
        out[dt] = round(1 - (1 - rules.get(dt, 0.0)) * (1 - parsers.get(dt, 0.0)), 4)
    return out


def confidence_of(scores: dict[str, float]) -> tuple[str | None, float]:
    if not scores:
        return None, 0.0
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    best, s1 = ranked[0]
    s2 = ranked[1][1] if len(ranked) > 1 else 0.0
    # A close runner-up lowers confidence: an ambiguous document must go to a person.
    conf = s1 * (1.0 if s1 - s2 >= 0.25 else 0.6 + 1.6 * (s1 - s2))
    return best, round(min(conf, MAX_RULE_CONFIDENCE), 4)


CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {"doc_type": {"type": "string", "enum": DOC_TYPES + ["unknown"]},
                   "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                   "reason": {"type": "string"}},
    "required": ["doc_type", "confidence"],
}
CLASSIFY_SYSTEM = ("You classify Indian tax and accounting documents. Choose exactly one doc_type from the enum, "
                   "or 'unknown' if the text does not clearly show the type. Never guess; give a calibrated "
                   "confidence between 0 and 1 and a one-line reason.")


def ai_classify(firm_id, text: str, filename: str, db=None) -> dict | None:
    from taxai.ai import gateway
    red, _ = gateway.redact((text or "")[:6000])
    try:
        res = gateway.complete(firm_id, "classify_document", system=CLASSIFY_SYSTEM, schema=CLASSIFY_SCHEMA, db=db,
                               messages=[{"role": "user", "content": f"Filename: {filename}\n\nDocument text:\n{red}"}])
    except gateway.AIUnavailable as e:
        return {"error": str(e)}
    d = res.data if isinstance(res.data, dict) else {}
    dt = d.get("doc_type")
    try:
        conf = max(0.0, min(float(d.get("confidence", 0)), MAX_RULE_CONFIDENCE))
    except (TypeError, ValueError):
        conf = 0.0
    if dt not in DOC_TYPES + ["unknown"]:
        return {"error": f"invalid doc_type from AI: {dt!r}"}
    return {"doc_type": dt, "confidence": conf, "reason": d.get("reason", ""), "route": res.route}


def classify(text: str, filename: str = "", mime: str = "", data: bytes = b"", pages: list | None = None,
             firm_id=None, db=None, use_ai: bool = True) -> dict:
    rules = rule_scores(text, filename)
    parsers = parser_scores(filename, mime, data, pages or [])
    scores = combine(rules, parsers)
    best, conf = confidence_of(scores)
    out = {"rule_scores": rules, "parser_scores": parsers, "scores": scores, "best_candidate": best,
           "best_confidence": conf, "method": "rules+parsers" if parsers else "rules", "ai": None}
    if best and conf >= ACCEPT:
        out.update(doc_type=best, confidence=conf)
        return out
    if use_ai and firm_id is not None:
        ai = ai_classify(firm_id, text, filename, db=db)
        out["ai"] = ai
        if ai and not ai.get("error") and ai["doc_type"] != "unknown" and ai["confidence"] >= ACCEPT:
            # Agreement with the rules' best candidate strengthens confidence; disagreement is capped.
            c = ai["confidence"] if ai["doc_type"] == best or not best else min(ai["confidence"], 0.75)
            out.update(doc_type=ai["doc_type"], confidence=round(c, 4), method=out["method"] + "+ai")
            return out
    out.update(doc_type="unknown", confidence=conf)
    return out


def page_classes(pages: list[dict], filename: str = "") -> list[dict]:
    """Per-page class (rules only) so mixed bundles (e.g. Form 16 + salary slips) stay visible."""
    res = []
    for p in pages:
        best, conf = confidence_of(rule_scores(p.get("text") or ""))
        res.append({"page_no": p["page_no"], "doc_type": best if best and conf >= ACCEPT else "unknown",
                    "confidence": conf})
    return res
