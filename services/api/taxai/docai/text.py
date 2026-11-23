"""Text layer helpers: Indian-script language detection (F-016), OCR (Tesseract -> vision -> unavailable)
and statement-period detection used by near-duplicate/version logic and renaming.
"""
import base64
import logging
import os
import re
import unicodedata
from datetime import date, timedelta

from taxai.docai.fields import ascii_digits, parse_date

log = logging.getLogger("taxai.docai")

# ---------------------------------------------------------------- F-016 language / script

SCRIPTS = [  # (script, first, last)
    ("Devanagari", 0x0900, 0x097F), ("Bengali", 0x0980, 0x09FF), ("Gurmukhi", 0x0A00, 0x0A7F),
    ("Gujarati", 0x0A80, 0x0AFF), ("Oriya", 0x0B00, 0x0B7F), ("Tamil", 0x0B80, 0x0BFF),
    ("Telugu", 0x0C00, 0x0C7F), ("Kannada", 0x0C80, 0x0CFF), ("Malayalam", 0x0D00, 0x0D7F),
    ("Arabic", 0x0600, 0x06FF),
]
SCRIPT_LANG = {"Bengali": "bn", "Gurmukhi": "pa", "Gujarati": "gu", "Oriya": "or", "Tamil": "ta",
               "Telugu": "te", "Kannada": "kn", "Malayalam": "ml", "Arabic": "ur", "Latin": "en"}
LANG_NAMES = {"en": "English", "hi": "Hindi", "mr": "Marathi", "bn": "Bengali", "as": "Assamese", "pa": "Punjabi",
              "gu": "Gujarati", "or": "Odia", "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "ml": "Malayalam",
              "ur": "Urdu", "und": "Undetermined"}
TESSERACT_LANG = {"en": "eng", "hi": "hin", "mr": "mar", "bn": "ben", "as": "asm", "pa": "pan", "gu": "guj",
                  "or": "ori", "ta": "tam", "te": "tel", "kn": "kan", "ml": "mal", "ur": "urd"}

# Marathi and Hindi share Devanagari; frequent function words separate them.
_MARATHI = {"आहे", "आणि", "च्या", "नाही", "मध्ये", "आहेत", "करण्यात", "येथे", "रक्कम", "शिल्लक", "पासून", "बँक"}
_HINDI = {"है", "और", "के", "में", "नहीं", "की", "से", "को", "हैं", "राशि", "शेष", "बैंक", "खाता"}


def script_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ch in text:
        cp = ord(ch)
        if ch.isascii():
            if ch.isalpha():
                counts["Latin"] = counts.get("Latin", 0) + 1
            continue
        for name, lo, hi in SCRIPTS:
            if lo <= cp <= hi:
                if unicodedata.category(ch)[0] in ("L", "M"):
                    counts[name] = counts.get(name, 0) + 1
                break
    return counts


def detect_language(text: str) -> tuple[str, dict]:
    """Returns (language code, details). An Indian script counts as the document language once it is
    at least 15% of the letters (regional statements usually carry English labels as well)."""
    counts = script_counts(text or "")
    total = sum(counts.values())
    if total < 3:
        return "und", {"scripts": counts, "reason": "too little text to determine a language"}
    indic = {k: v for k, v in counts.items() if k != "Latin"}
    best_indic = max(indic, key=indic.get) if indic else None
    if best_indic and indic[best_indic] / total >= 0.15:
        script = best_indic
    else:
        script = "Latin"
    if script == "Devanagari":
        words = set(re.findall(r"[ऀ-ॿ]+", text))
        mr, hi = len(words & _MARATHI), len(words & _HINDI)
        lang = "mr" if mr > hi else "hi"
    elif script == "Bengali":
        lang = "as" if re.search("[ৰৱ]", text) else "bn"  # ৰ ৱ are Assamese-only letters
    else:
        lang = SCRIPT_LANG[script]
    shares = {k: round(v / total, 3) for k, v in counts.items()}
    return lang, {"scripts": shares, "primary_script": script, "mixed": len([v for v in shares.values() if v >= 0.15]) > 1}


# ---------------------------------------------------------------- word/text assembly

def words_to_text(words: list) -> str:
    """Group [x0,y0,x1,y1,text] words into lines by vertical position (for OCR output)."""
    if not words:
        return ""
    ws = sorted(words, key=lambda w: (round((w[1] + w[3]) / 2 / 4), w[0]))
    lines, cur, cur_y = [], [], None
    for w in ws:
        yc = (w[1] + w[3]) / 2
        h = max(1.0, w[3] - w[1])
        if cur_y is not None and abs(yc - cur_y) > h * 0.6:
            lines.append(" ".join(x[4] for x in sorted(cur, key=lambda x: x[0])))
            cur = []
        cur.append(w)
        cur_y = yc if cur_y is None or len(cur) == 1 else (cur_y * (len(cur) - 1) + yc) / len(cur)
    if cur:
        lines.append(" ".join(x[4] for x in sorted(cur, key=lambda x: x[0])))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- OCR

class OCRUnavailable(Exception):
    pass


def _ocr_langs() -> str:
    return os.environ.get("TAXAI_OCR_LANGS", "eng+hin")


def tesseract_available() -> bool:
    try:
        import pytesseract  # noqa: F401
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def ocr_tesseract(png: bytes, scale: float) -> list:
    import io
    import pytesseract
    from PIL import Image
    img = Image.open(io.BytesIO(png))
    installed = set(pytesseract.get_languages(config=""))
    langs = "+".join(l for l in _ocr_langs().split("+") if l in installed) or "eng"
    d = pytesseract.image_to_data(img, lang=langs, output_type=pytesseract.Output.DICT)
    words = []
    for i, t in enumerate(d["text"]):
        t = (t or "").strip()
        try:
            conf = float(d["conf"][i])
        except (TypeError, ValueError):
            conf = -1
        if not t or conf < 0:
            continue
        x, y, w, h = d["left"][i], d["top"][i], d["width"][i], d["height"][i]
        words.append([round(x / scale, 2), round(y / scale, 2), round((x + w) / scale, 2), round((y + h) / scale, 2), t])
    return words


OCR_SCHEMA = {
    "type": "object",
    "properties": {
        "words": {"type": "array", "items": {
            "type": "object",
            "properties": {"text": {"type": "string"},
                           "bbox": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4}},
            "required": ["text", "bbox"]}},
    },
    "required": ["words"],
}
OCR_SYSTEM = ("Transcribe every word on this scanned page exactly as printed, in reading order, in its original "
              "script. For each word return its bounding box as [x0, y0, x1, y1] fractions of the page width/height "
              "(origin top-left). Do not correct, translate, infer or complete anything that is not legible.")


def ocr_vision(firm_id, png: bytes, width: float, height: float, db=None) -> list:
    from taxai.ai import gateway
    res = gateway.complete(firm_id, "ocr_page", system=OCR_SYSTEM,
                           messages=[{"role": "user", "content": "Transcribe this page with word boxes."}],
                           schema=OCR_SCHEMA, db=db,
                           documents=[{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                                    "data": base64.b64encode(png).decode()}}])
    words = []
    for w in (res.data or {}).get("words", []):
        t, bb = str(w.get("text", "")).strip(), w.get("bbox") or []
        if not t or len(bb) != 4:
            continue
        x0, y0, x1, y1 = (max(0.0, min(1.0, float(v))) for v in bb)
        words.append([round(x0 * width, 2), round(y0 * height, 2), round(x1 * width, 2), round(y1 * height, 2), t])
    return words


def ocr_page(firm_id, png: bytes, scale: float, width: float, height: float, db=None, allow_vision: bool = True):
    """Returns (words, engine). Raises OCRUnavailable when no engine can read the page."""
    if tesseract_available():
        try:
            return ocr_tesseract(png, scale), "tesseract"
        except Exception as e:  # broken install / missing language data: fall through to vision
            log.warning("tesseract failed: %s", e)
    if allow_vision:
        from taxai.ai.gateway import AIUnavailable
        try:
            return ocr_vision(firm_id, png, width, height, db=db), "vision"
        except AIUnavailable as e:
            raise OCRUnavailable(str(e))
    raise OCRUnavailable("vision OCR disabled for this firm")


# ---------------------------------------------------------------- period detection

_D = r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{1,2}[\s\-][A-Za-z]{3,9}[\s\-,]*\d{2,4}|\d{4}-\d{2}-\d{2})"
_RANGE = re.compile(_D + r"\s*(?:to|till|until|upto|up to|-|–|—)\s*" + _D, re.I)
_FY = re.compile(r"(?:F\.?\s?Y\.?|Financial\s+Year|Tax\s+Year)\s*[:\-]?\s*(20\d\d)\s*[-–/]\s*(\d{2,4})", re.I)
_AY = re.compile(r"(?:A\.?\s?Y\.?|Assessment\s+Year)\s*[:\-]?\s*(20\d\d)\s*[-–/]\s*(\d{2,4})", re.I)
_MONTH = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
                    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[\s,\-']*(20\d\d)\b", re.I)


def _fy_key(start_year: int) -> str:
    return f"FY{start_year}-{(start_year + 1) % 100:02d}"


def detect_period(text: str) -> dict | None:
    """{'start','end','key'} where key is 'YYYY-MM' (month), 'FY2025-26' (year) or 'YYYYMMDD-YYYYMMDD'."""
    t = ascii_digits(text or "")[:20000]
    m = _RANGE.search(t)
    if m:
        a, b = parse_date(m.group(1)), parse_date(m.group(2))
        if a and b and a <= b:
            return {"start": a.isoformat(), "end": b.isoformat(), "key": _range_key(a, b)}
    m = _FY.search(t)
    if m:
        y = int(m.group(1))
        return {"start": date(y, 4, 1).isoformat(), "end": date(y + 1, 3, 31).isoformat(), "key": _fy_key(y)}
    m = _AY.search(t)
    if m:
        y = int(m.group(1)) - 1
        return {"start": date(y, 4, 1).isoformat(), "end": date(y + 1, 3, 31).isoformat(), "key": _fy_key(y)}
    m = _MONTH.search(t)
    if m:
        mo = parse_date(f"1 {m.group(1)[:3]} {m.group(2)}")
        if mo:
            nxt = date(mo.year + (mo.month == 12), mo.month % 12 + 1, 1)
            return {"start": mo.isoformat(), "end": (nxt - timedelta(days=1)).isoformat(), "key": mo.strftime("%Y-%m")}
    return None


def _range_key(a: date, b: date) -> str:
    if a.day == 1 and (b + timedelta(days=1)).day == 1 and (a.year, a.month) == (b.year, b.month):
        return a.strftime("%Y-%m")
    if (a.month, a.day) == (4, 1) and (b.month, b.day) == (3, 31) and b.year == a.year + 1:
        return _fy_key(a.year)
    return f"{a:%Y%m%d}-{b:%Y%m%d}"
