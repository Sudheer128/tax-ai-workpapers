"""F-014 standardised names: FY<fy>_<client>_<doctype>_<period>_<seq>.<ext>

The original filename is never changed (documents.original_filename). The generated name is a
suggestion: once a person edits it via PATCH /documents/{id}, reprocessing keeps their name.
"""
import re
import unicodedata


def slug(s: str, max_len: int = 40) -> str:
    s = unicodedata.normalize("NFKC", s or "").strip()
    s = re.sub(r"[^\w]+", "-", s, flags=re.UNICODE).strip("-_")
    s = s.replace("_", "-")
    return (s[:max_len].strip("-") or "unnamed")


def prefix(financial_year: str, client_name: str, doc_type: str | None, period_key: str | None) -> str:
    dt = (doc_type or "unknown").replace("_", "-")
    return f"FY{financial_year}_{slug(client_name)}_{dt}_{period_key or 'undated'}"


def build(pfx: str, seq: int, original_filename: str) -> str:
    ext = original_filename.rsplit(".", 1)[-1].lower() if "." in original_filename else "bin"
    ext = re.sub(r"[^a-z0-9]", "", ext)[:8] or "bin"
    return f"{pfx}_{seq:02d}.{ext}"


def seq_of(name: str | None, pfx: str) -> int | None:
    m = re.fullmatch(re.escape(pfx) + r"_(\d{2,})\.[a-z0-9]+", name or "")
    return int(m.group(1)) if m else None
