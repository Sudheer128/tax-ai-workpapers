"""DB-free document analysis shared by the pipeline stages and the eval harness."""
import base64
import importlib
import logging

from taxai.docai import text as textmod
from taxai.docai.extract import llm_extract
from taxai.docai.fields import critical_keys, spec
from taxai.sandbox import SandboxError, run

log = logging.getLogger("taxai.docai")

IMAGE_MIMES = {"image/png", "image/jpeg"}
TEXT_MIMES = {"text/csv", "text/plain", "application/json", "application/xml"}
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def read(filename: str, mime: str, data: bytes) -> dict:
    """Text layer for any supported upload. PDFs/images -> pages with word boxes (sandboxed)."""
    if mime == "application/pdf":
        return run("taxai.docai.sandboxed:analyze", data, kind="pdf")
    if mime in IMAGE_MIMES:
        return run("taxai.docai.sandboxed:analyze", data, kind="image")
    if mime == XLSX_MIME:
        out = run("xlsx_read", data)
        lines = []
        for sh in out.get("sheets", []):
            lines.append(f"[{sh['name']}]")
            for r in sh["rows"][:2000]:
                lines.append("  ".join("" if v is None else str(v) for v in r).strip())
        return {"kind": "sheet", "page_count": None, "pages": [], "text": "\n".join(lines), "metadata": {}}
    if mime in TEXT_MIMES:
        return {"kind": "text", "page_count": None, "pages": [], "metadata": {},
                "text": data.decode("utf-8-sig", errors="replace")[:500000]}
    return {"kind": "other", "page_count": None, "pages": [], "text": "", "metadata": {}}


def ocr(firm_id, analysis: dict, db=None, allow_vision: bool = True) -> dict:
    """OCR every text-less, non-blank page in place. Returns {engine, pages, unavailable: [{page_no, reason}]}."""
    info = {"engine": None, "pages": [], "unavailable": []}
    for p in analysis.get("pages") or []:
        if p.get("words") or not p.get("png_b64"):
            continue
        if (p.get("metrics") or {}).get("ink_ratio", 1) < 0.003:
            continue  # blank page; nothing to read
        try:
            words, engine = textmod.ocr_page(firm_id, base64.b64decode(p["png_b64"]), p.get("png_scale") or 1.0,
                                             p["width"], p["height"], db=db, allow_vision=allow_vision)
        except textmod.OCRUnavailable as e:
            info["unavailable"].append({"page_no": p["page_no"], "reason": str(e)})
            continue
        p["words"], p["text"], p["ocr"] = words, textmod.words_to_text(words), True
        info["engine"] = engine
        info["pages"].append(p["page_no"])
    return info


def full_text(analysis: dict) -> str:
    if analysis.get("pages"):
        return "\n".join(p.get("text") or "" for p in analysis["pages"])
    return analysis.get("text") or ""


def parser_fields(doc_type: str, filename: str, mime: str, data: bytes, pages: list) -> list[dict]:
    """Fields from DOCAI-A's deterministic parsers when installed (eval harness only; in the pipeline they
    are persisted by stage 60)."""
    try:
        reg = importlib.import_module("taxai.parsers.registry")
        res = reg.parse(doc_type, filename, mime, data, pages)
    except Exception:
        return []
    out = []
    for f in getattr(res, "fields", None) or []:
        g = (lambda k, f=f: f.get(k) if isinstance(f, dict) else getattr(f, k, None))
        if g("field_key"):
            out.append({k: g(k) for k in ("field_key", "data_type", "value_text", "value_paise", "value_date",
                                         "confidence", "critical", "page_no", "bbox", "snippet")}
                       | {"extractor": g("extractor") or "parser"})
    return out


def fallback_keys(doc_type: str, present: list[dict]) -> list[str]:
    """Critical keys with no usable value after the parsers ran."""
    have = {f["field_key"] for f in present
            if any(f.get(k) is not None for k in ("value_text", "value_paise", "value_date"))}
    return [k for k in critical_keys(doc_type) if k not in have and spec(doc_type, k) is not None]


def extract(firm_id, doc_type: str, pages: list, filename: str = "", mime: str = "", data: bytes = b"",
            db=None) -> list[dict]:
    fields = parser_fields(doc_type, filename, mime, data, pages)
    missing = fallback_keys(doc_type, fields)
    if missing and pages:
        fields += llm_extract(firm_id, doc_type, pages, missing, db=db)
    return fields


__all__ = ["read", "ocr", "full_text", "extract", "fallback_keys", "SandboxError"]
