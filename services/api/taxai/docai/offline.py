"""Deterministic offline stand-ins for the docai gateway tasks (TAXAI_AI_PROVIDER=offline).

- classify_document: keyword vote over the redacted text; abstains ("unknown") when nothing matches.
- extract_fields: label-anchored reading of the redacted text that returns verbatim quotes, exactly the
  contract a real model must honour (the caller still verifies every quote against page words).
- ocr_page: intentionally NOT registered. Offline there is no vision model, so scanned pages without
  Tesseract are flagged "OCR unavailable" instead of being given invented text.
"""
import json
import re

from taxai.ai.gateway import AIResult, register_offline
from taxai.docai.classify import ACCEPT, confidence_of, rule_scores
from taxai.docai.extract import FIELDS_MARK
from taxai.docai.fields import DATE_PATTERNS, ascii_digits

_PAGE = re.compile(r"^=== Page (\d+) ===$", re.M)
_MONEY_TOKEN = re.compile(r"(?:₹|Rs\.?|INR)?\s*-?\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|(?:₹|Rs\.?|INR)?\s*-?\d+\.\d{1,2}")
_PLACEHOLDER = re.compile(r"\[[A-Z]+_\d+\]")


def _user_text(messages) -> str:
    return "\n".join(m["content"] if isinstance(m.get("content"), str) else json.dumps(m.get("content"))
                     for m in messages if m.get("role") == "user")


def offline_classify(system, messages, schema, documents) -> AIResult:
    text = _user_text(messages)
    best, conf = confidence_of(rule_scores(text))
    if not best or conf < ACCEPT * 0.8:
        return AIResult(data={"doc_type": "unknown", "confidence": round(conf, 3),
                              "reason": "no distinctive markers (offline)"}, model="offline-rules")
    return AIResult(data={"doc_type": best, "confidence": round(min(0.9, conf + 0.15), 3),
                          "reason": "keyword markers (offline)"}, model="offline-rules")


def _value_after(rest: str, ftype: str, pattern: str | None):
    if ftype == "money":
        m = _MONEY_TOKEN.search(rest)
        return (m.group(0).strip(), m.end()) if m else None
    if ftype == "date":
        best = None
        for pat in DATE_PATTERNS:
            m = pat.search(ascii_digits(rest))
            if m and (best is None or m.start() < best[2]):
                best = (rest[m.start():m.end()], m.end(), m.start())
        return (best[0], best[1]) if best else None
    m = _PLACEHOLDER.search(rest)
    if m and m.start() < 6:
        return m.group(0), m.end()
    if ftype == "id" and pattern:
        m = re.search(pattern, rest.upper())
        return (rest[m.start():m.end()], m.end()) if m else None
    v = rest.strip(" :-\t").split("  ")[0].strip()
    return (v, rest.index(v) + len(v)) if v else None


def offline_extract(system, messages, schema, documents) -> AIResult:
    text = _user_text(messages)
    try:
        req = json.loads(text.split(FIELDS_MARK, 1)[1].split("\n", 1)[0])
    except (IndexError, ValueError):
        req = []
    pages, pos = [], [(m.start(), int(m.group(1)), m.end()) for m in _PAGE.finditer(text)]
    for i, (_, n, end) in enumerate(pos):
        stop = pos[i + 1][0] if i + 1 < len(pos) else len(text)
        pages.append((n, text[end:stop]))
    out = []
    for f in req:
        found = None
        for label in sorted(f.get("labels", []), key=len, reverse=True):
            for n, body in pages:
                for line in body.splitlines():
                    i = line.lower().find(label.lower())
                    if i < 0:
                        continue
                    rest = line[i + len(label):]
                    got = _value_after(rest, f["type"], None)
                    if got:
                        value, end = got
                        found = {"field_key": f["key"], "value": value, "quote": line[i:i + len(label) + end].strip(),
                                 "page_no": n, "confidence": 0.9}
                        break
                if found:
                    break
            if found:
                break
        out.append(found or {"field_key": f["key"], "value": None, "quote": None, "page_no": None, "confidence": 0.0})
    return AIResult(data={"fields": out}, model="offline-rules")


register_offline("classify_document", offline_classify)
register_offline("extract_fields", offline_extract)
