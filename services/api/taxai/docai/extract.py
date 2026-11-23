"""F-010 / AI-02 LLM fallback extraction and AI-03 evidence locator.

The LLM (gateway task "extract_fields") is asked only for critical fields that deterministic
parsers did not produce. It must return a verbatim quote for every value. We then:
1. locate the quote in the page words (page_no + word boxes); not found -> value null;
2. re-read the value from the located words deterministically (money via Decimal -> paise,
   dates day-first) and require it to agree with what the model said; disagreement -> null;
3. use the boxes of the words holding the value as the evidence region.
So a value can only exist if it is literally present in the source (no invented values, AI-02).
"""
import json
import logging
import re

from taxai.docai import ENGINE_VERSION
from taxai.docai.fields import (FieldSpec, looks_like_money, norm_text, parse_date, parse_id, parse_money,
                                specs_for, text_in)

log = logging.getLogger("taxai.docai")

EXTRACTOR = "llm_fallback"
NATIVE_CONFIDENCE = 0.85   # located + verified on a native text layer
OCR_CONFIDENCE = 0.6       # located on OCR text: lower, OCR may misread digits


# ---------------------------------------------------------------- evidence locator (AI-03)

def _page_tokens(page: dict) -> list[tuple[int, str]]:
    return [(i, t) for i, w in enumerate(page.get("words") or []) if (t := norm_text(str(w[4])))]


def locate(quote: str, pages: list[dict], prefer_page: int | None = None) -> tuple[dict, list[int]] | None:
    """Find a quote in page words. Matching is on concatenated normalised tokens, so differences in
    spacing/punctuation ("Balance:" vs "Balance") do not matter but every character must be present."""
    target = norm_text(quote)
    if not target:
        return None
    ordered = sorted(pages, key=lambda p: (p.get("page_no") != prefer_page, p.get("page_no")))
    for page in ordered:
        toks = _page_tokens(page)
        for s in range(len(toks)):
            first = len(toks[s][1])
            acc, idx = "", []
            for j in range(s, len(toks)):
                acc += toks[j][1]
                idx.append(toks[j][0])
                pos = acc.find(target)
                # the quote must begin inside the first word (e.g. "₹1,23,456" quoted as "1,23,456")
                if 0 <= pos < first:
                    return page, idx
                if len(acc) >= len(target) + first:
                    break
    return None


def union_bbox(words: list, idx: list[int]) -> list[float]:
    ws = [words[i] for i in idx]
    return [round(min(w[0] for w in ws), 2), round(min(w[1] for w in ws), 2),
            round(max(w[2] for w in ws), 2), round(max(w[3] for w in ws), 2)]


def text_in_bbox(page: dict, bbox: list[float], pad: float = 1.0) -> str:
    """Words whose centre lies in the box (used to validate citations)."""
    x0, y0, x1, y1 = bbox
    out = []
    for w in page.get("words") or []:
        cx, cy = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        if x0 - pad <= cx <= x1 + pad and y0 - pad <= cy <= y1 + pad:
            out.append(str(w[4]))
    return " ".join(out)


def citation_valid(data_type: str, value_text, value_paise, value_date, page: dict, bbox: list) -> bool:
    """AI-03: the words inside the cited box contain the value."""
    inside = text_in_bbox(page, bbox)
    if data_type == "money" and value_paise is not None:
        for t in inside.split():
            p = parse_money(t.strip(":;"))
            if p is not None and abs(p) == abs(value_paise):
                return True
        return False
    if data_type == "date" and value_date is not None:
        for n in (1, 2, 3):
            toks = inside.split()
            for k in range(len(toks) - n + 1):
                if parse_date(" ".join(toks[k:k + n])) == value_date:
                    return True
        return False
    return text_in(value_text, inside)  # canonical periods ("2025-04") also match "April 2025"


def _resolve(sp: FieldSpec, model_value, words: list, idx: list[int]):
    """Returns (value_text, value_paise, value_date, value_word_idx) or None if unsupported."""
    if model_value is None or str(model_value).strip() == "":
        return None
    mv = str(model_value).strip()
    if sp.data_type == "money":
        want = parse_money(mv)
        if want is None:
            return None
        for i in idx:
            tok = str(words[i][4])
            got = parse_money(tok.strip(":;")) if looks_like_money(tok) or re.fullmatch(r"\d+", tok.strip(":;")) else None
            if got is not None and abs(got) == abs(want):
                return tok.strip(":;"), got, None, [i]
        return None
    if sp.data_type == "date":
        want = parse_date(mv)
        if want is None:
            return None
        for n in (1, 2, 3):  # dates may span up to three words ("31 Mar 2026")
            for k in range(len(idx) - n + 1):
                chunk = idx[k:k + n]
                txt = " ".join(str(words[i][4]) for i in chunk)
                if parse_date(txt) == want:
                    return txt, None, want, chunk
        return None
    # id / text: the normalised value must be contained in the located words
    v = parse_id(mv, sp.pattern) if sp.data_type == "id" else mv
    nv = norm_text(v)
    if not nv:
        return None
    for k in range(len(idx)):
        acc, chunk = "", []
        for i in idx[k:]:
            acc += norm_text(str(words[i][4]))
            chunk.append(i)
            if nv in acc:
                return v, None, None, chunk
            if len(acc) > len(nv) + 40:
                break
    return None


def evidence_for(sp: FieldSpec, value, quote: str, pages: list[dict], prefer_page: int | None, critical: bool) -> dict:
    """Build an ExtractedField-shaped dict for a model-proposed (value, quote)."""
    base = {"field_key": sp.key, "data_type": sp.data_type, "value_text": None, "value_paise": None,
            "value_date": None, "confidence": 0.0, "critical": critical, "page_no": None, "bbox": None,
            "snippet": None, "extractor": EXTRACTOR, "parser_version": ENGINE_VERSION, "note": None}
    if value is None or not quote:
        base["note"] = "AI found no supported value"
        return base
    hit = locate(quote, pages, prefer_page)
    if not hit:
        base["note"] = "quoted evidence not found in the document; value withheld"
        return base
    page, idx = hit
    words = page["words"]
    res = _resolve(sp, value, words, idx)
    if not res:
        base.update(page_no=page["page_no"], bbox=union_bbox(words, idx), snippet=" ".join(str(words[i][4]) for i in idx),
                    note="value not supported by the quoted evidence; value withheld")
        return base
    vtext, vpaise, vdate, vidx = res
    conf = OCR_CONFIDENCE if page.get("ocr") else NATIVE_CONFIDENCE
    base.update(value_text=vtext, value_paise=vpaise, value_date=vdate, confidence=conf, page_no=page["page_no"],
                bbox=union_bbox(words, vidx), snippet=" ".join(str(words[i][4]) for i in idx))
    return base


# ---------------------------------------------------------------- LLM fallback (gateway task "extract_fields")

EXTRACT_SYSTEM = (
    "You extract fields from Indian tax and accounting documents. For each requested field return the value "
    "exactly as printed and a verbatim quote (copied character-for-character from the document text, including "
    "the label next to the value) plus the page number. If a field is not clearly present, return null for value "
    "and quote. Never calculate, infer, reformat or guess values. Identifiers may appear as placeholders like "
    "[PAN_1]; copy placeholders unchanged.")


def extract_schema(keys: list[str]) -> dict:
    return {"type": "object", "properties": {"fields": {"type": "array", "items": {
        "type": "object",
        "properties": {"field_key": {"type": "string", "enum": keys}, "value": {"type": ["string", "null"]},
                       "quote": {"type": ["string", "null"]}, "page_no": {"type": ["integer", "null"]},
                       "confidence": {"type": "number", "minimum": 0, "maximum": 1}},
        "required": ["field_key", "value", "quote", "page_no"]}}}, "required": ["fields"]}


FIELDS_MARK = "REQUESTED_FIELDS_JSON:"
PAGE_MARK = "=== Page {n} ==="


def build_prompt(doc_type: str, pages: list[dict], wanted: list[FieldSpec]) -> tuple[str, dict]:
    from taxai.ai.gateway import redact
    # NBSP/narrow spaces (common in Indic PDFs) become plain spaces; quote matching ignores whitespace anyway.
    body = "\n".join(PAGE_MARK.format(n=p["page_no"]) + "\n" + re.sub(r"[   ]", " ", p.get("text") or "")
                     for p in pages)[:60000]
    red, mapping = redact(body)
    req = [{"key": s.key, "type": s.data_type, "labels": list(s.labels)} for s in wanted]
    msg = (f"Document type: {doc_type}\n{FIELDS_MARK}{json.dumps(req, ensure_ascii=False)}\n\n"
           f"Document text by page:\n{red}")
    return msg, mapping


def llm_extract(firm_id, doc_type: str, pages: list[dict], keys: list[str], db=None) -> list[dict]:
    """Returns ExtractedField-shaped dicts for `keys` (one per key, value null when unsupported)."""
    from taxai.ai import gateway
    wanted = [s for s in specs_for(doc_type) if s.key in keys]
    if not wanted:
        return []
    critical = set(keys)
    msg, mapping = build_prompt(doc_type, pages, wanted)
    proposals: dict[str, dict] = {}
    note = None
    try:
        res = gateway.complete(firm_id, "extract_fields", system=EXTRACT_SYSTEM, db=db,
                               messages=[{"role": "user", "content": msg}], schema=extract_schema([s.key for s in wanted]))
        for item in (res.data or {}).get("fields", []) if isinstance(res.data, dict) else []:
            k = item.get("field_key")
            if k in {s.key for s in wanted} and k not in proposals:
                proposals[k] = item
    except gateway.AIUnavailable as e:
        note = f"AI extraction unavailable: {e}"
    out = []
    for sp in wanted:
        item = proposals.get(sp.key) or {}
        value = item.get("value")
        quote = item.get("quote")
        if value is not None:
            value = gateway.restore(str(value), mapping)
        if quote is not None:
            quote = gateway.restore(str(quote), mapping)
        f = evidence_for(sp, value, quote, pages, item.get("page_no"), sp.key in critical)
        try:
            mc = float(item.get("confidence", 1.0))
        except (TypeError, ValueError):
            mc = 1.0
        if f["confidence"]:
            f["confidence"] = round(min(f["confidence"], max(0.0, mc)), 4)
        if note and not proposals:
            f["note"] = note
        out.append(f)
    return out
