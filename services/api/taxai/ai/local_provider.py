"""Self-hosted model route (AI-12): an Ollama-compatible `/api/chat` endpoint.

The endpoint URL is deployment configuration (`TAXAI_LOCAL_AI_URL`), never firm-supplied.
Native citations are not available, so documents are numbered and the model is asked to cite
`[n]`; markers are mapped back to document indexes. Callers still verify every cited number.
"""
import json
import re

import httpx

from taxai.ai.gateway import AIProviderError, AIResult
from taxai.ai.settings import ai_settings

_MARK = re.compile(r"\[(\d{1,3})\]")
_SPACE_PUNCT = re.compile(r"\s+([.,;:!?])")


def _strip_markers(text: str) -> str:
    return _SPACE_PUNCT.sub(r"\1", _MARK.sub("", text)).strip()


def marker_citations(text: str, documents: list[dict]) -> tuple[str, list[dict]]:
    """Map `[n]` markers to documents. Each cited sentence is its own claim (markers removed), like native citations."""
    from taxai.ai.grounding import sentences
    cites = []
    for sent in sentences(text):
        claim = _strip_markers(sent)
        for m in _MARK.finditer(sent):
            i = int(m.group(1)) - 1
            if 0 <= i < len(documents):
                cites.append({"type": "marker", "document_index": i, "document_title": documents[i].get("title"),
                              "cited_text": _doc_text(documents[i]), "start": None, "end": None, "claim": claim})
    return _strip_markers(text), cites


def _http() -> httpx.Client:
    return httpx.Client(timeout=ai_settings().local_ai_timeout_s)


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if isinstance(b, dict) and b.get("type") == "text":
            out.append(b.get("text", ""))
    return "\n".join(out)


def _doc_text(d: dict) -> str:
    src = d.get("source") or {}
    if src.get("type") == "text":
        return src.get("data", "")
    if src.get("type") == "content":
        return _text_of(src.get("content"))
    return ""


def build_request(*, system, messages, schema, documents, citations) -> dict:
    s = ai_settings()
    sys_parts = [system or ""]
    if documents:
        listing = "\n\n".join(f"[{i + 1}] {d.get('title') or 'Document'}\n{_doc_text(d)}" for i, d in enumerate(documents))
        sys_parts.append("Source documents:\n" + listing)
        if citations:
            sys_parts.append("Cite the source for every statement with its number in square brackets, e.g. [1].")
    msgs = [{"role": "system", "content": "\n\n".join(p for p in sys_parts if p)}]
    msgs += [{"role": m["role"], "content": _text_of(m.get("content"))} for m in messages]
    req = {"model": s.local_ai_model, "messages": msgs, "stream": False}
    if schema is not None:
        req["format"] = schema
    return req


def call(*, firm_id, task, system, messages, schema=None, documents=None, citations=False, db=None,
         options: dict | None = None) -> AIResult:
    url = ai_settings().local_ai_url
    if not url:
        raise AIProviderError("local model endpoint not configured", retryable=False)
    req = build_request(system=system, messages=messages, schema=schema, documents=documents, citations=citations)
    try:
        with _http() as h:
            r = h.post(url.rstrip("/") + "/api/chat", json=req)
            r.raise_for_status()
            body = r.json()
    except httpx.HTTPStatusError as e:
        raise AIProviderError(f"local model HTTP {e.response.status_code}", retryable=e.response.status_code >= 500)
    except (httpx.HTTPError, ValueError) as e:
        raise AIProviderError(f"local model error: {type(e).__name__}")
    text = (body.get("message") or {}).get("content", "")
    data = None
    if schema is not None:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise AIProviderError(f"local model returned invalid JSON: {e}", retryable=False)
    cites = []
    if citations and documents:
        text, cites = marker_citations(text, documents)
    usage = {"input_tokens": int(body.get("prompt_eval_count") or 0), "output_tokens": int(body.get("eval_count") or 0),
             "cost_micros": 0}
    return AIResult(text=text, data=data, citations=cites, model=body.get("model") or req["model"], route="local",
                    usage=usage)
