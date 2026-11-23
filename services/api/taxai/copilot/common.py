"""Helpers shared by copilot features."""
import json
from contextlib import contextmanager

from fastapi import HTTPException

from taxai.ai.gateway import AIDisabled, AIUnavailable

EVIDENCE_MARK = "EVIDENCE_JSON:"
DRAFT_LABEL = "AI draft"


@contextmanager
def ai_http_errors():
    """Map gateway failures to HTTP: disabled -> 403, anything else unavailable -> 503."""
    try:
        yield
    except AIDisabled as e:
        raise HTTPException(403, str(e))
    except AIUnavailable as e:
        raise HTTPException(503, f"AI unavailable: {e}")


def evidence_message(instruction: str, payload: dict) -> list[dict]:
    """One user message: instruction + the evidence as JSON (labels only, never internal ids)."""
    return [{"role": "user", "content": f"{instruction}\n\n{EVIDENCE_MARK}\n{json.dumps(payload, ensure_ascii=False, indent=1)}"}]


def evidence_from_messages(messages: list[dict]) -> dict:
    """Used by offline handlers to read the evidence the caller sent."""
    for m in reversed(messages):
        c = m.get("content")
        text = c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c or [] if isinstance(b, dict))
        if EVIDENCE_MARK in text:
            return json.loads(text.split(EVIDENCE_MARK, 1)[1])
    return {}


def user_text(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            return c
        return "\n".join(b.get("text", "") for b in c or [] if isinstance(b, dict) and b.get("type") == "text")
    return ""


def doc_text(d: dict) -> str:
    src = d.get("source") or {}
    return src.get("data", "") if src.get("type") == "text" else ""


def text_document(title: str, text: str, context: str | None = None) -> dict:
    d = {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": text},
         "title": title[:250], "citations": {"enabled": True}}
    if context:
        d["context"] = context
    return d
