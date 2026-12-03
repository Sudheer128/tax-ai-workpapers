"""Mistral La Plateforme route (AI-12): OpenAI-style `/v1/chat/completions`.

Same contract as the other providers. Native citations are not available, so documents are numbered
and the model is asked to cite `[n]` (as the local route does); callers still verify every cited number.
Structured output uses `response_format: json_schema`; if the API rejects the schema, the call is
retried once in JSON mode with the schema in the prompt. Text-only: image blocks are not sent.

`chat_call` is shared by every OpenAI-style chat-completions route (Mistral, Gemini).
"""
import json
from dataclasses import dataclass
from typing import Callable

import httpx

from taxai.ai.gateway import AIProviderError, AIResult
from taxai.ai.local_provider import _MARK, _doc_text, _text_of
from taxai.ai.settings import ai_settings


@dataclass
class ChatSpec:
    route: str
    label: str
    api_key: str | None
    model: str
    api_url: str
    http: Callable[[], httpx.Client]


def _http() -> httpx.Client:
    return httpx.Client(timeout=ai_settings().mistral_timeout_s)


def _spec() -> ChatSpec:
    s = ai_settings()
    return ChatSpec("mistral", "Mistral", s.mistral_api_key, s.mistral_model, s.mistral_api_url, lambda: _http())


def build_request(*, system, messages, schema, documents, citations, model, max_tokens=None, json_mode=False) -> dict:
    sys_parts = [system or ""]
    if documents:
        listing = "\n\n".join(f"[{i + 1}] {d.get('title') or 'Document'}\n{_doc_text(d)}" for i, d in enumerate(documents))
        sys_parts.append("Source documents:\n" + listing)
        if citations:
            sys_parts.append("Cite the source for every statement with its number in square brackets, e.g. [1].")
    if schema is not None and json_mode:
        sys_parts.append("Reply with one JSON object only, matching this JSON schema:\n" + json.dumps(schema))
    msgs = [{"role": "system", "content": "\n\n".join(p for p in sys_parts if p)}]
    msgs += [{"role": m["role"], "content": _text_of(m.get("content"))} for m in messages]
    req = {"model": model, "messages": msgs}
    if max_tokens:
        req["max_tokens"] = int(max_tokens)
    if schema is not None:
        req["response_format"] = ({"type": "json_object"} if json_mode else
                                  {"type": "json_schema", "json_schema": {"name": "output", "schema": schema, "strict": True}})
    return req


def chat_call(spec: ChatSpec, *, system, messages, schema=None, documents=None, citations=False,
              options: dict | None = None) -> AIResult:
    if not spec.api_key:
        raise AIProviderError(f"{spec.label} API key not configured", retryable=False)
    kw = dict(system=system, messages=messages, schema=schema, documents=documents, citations=citations,
              model=spec.model, max_tokens=(options or {}).get("max_tokens"))

    def post(req: dict) -> dict:
        with spec.http() as h:
            r = h.post(spec.api_url.rstrip("/") + "/chat/completions", json=req,
                       headers={"Authorization": f"Bearer {spec.api_key}"})
            r.raise_for_status()
            return r.json()

    try:
        try:
            body = post(build_request(**kw))
        except httpx.HTTPStatusError as e:
            if schema is None or e.response.status_code != 400:
                raise
            body = post(build_request(**kw, json_mode=True))  # schema not accepted: JSON mode instead
    except httpx.HTTPStatusError as e:
        code = e.response.status_code
        raise AIProviderError(f"{spec.label} HTTP {code}", retryable=code == 429 or code >= 500)
    except (httpx.HTTPError, ValueError) as e:
        raise AIProviderError(f"{spec.label} error: {type(e).__name__}")
    choice = (body.get("choices") or [{}])[0]
    text = _text_of((choice.get("message") or {}).get("content", ""))
    data = None
    if schema is not None:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise AIProviderError(f"{spec.label} returned invalid JSON: {e}", retryable=False)
    cites = []
    if citations and documents:
        for m in _MARK.finditer(text):
            i = int(m.group(1)) - 1
            if 0 <= i < len(documents):
                cites.append({"type": "marker", "document_index": i, "document_title": documents[i].get("title"),
                              "cited_text": _doc_text(documents[i]), "start": None, "end": None, "claim": text})
        text = _MARK.sub("", text).strip()
    u = body.get("usage") or {}
    tin, tout = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
    from taxai.ai.routing import PROVIDERS
    price = PROVIDERS[spec.route]["cost"]
    usage = {"input_tokens": tin, "output_tokens": tout,
             "cost_micros": int(tin * price["input_usd_per_mtok"] + tout * price["output_usd_per_mtok"])}
    return AIResult(text=text, data=data, citations=cites, model=body.get("model") or spec.model,
                    route=spec.route, usage=usage, refused=choice.get("finish_reason") == "content_filter")


def call(*, firm_id, task, system, messages, schema=None, documents=None, citations=False, db=None,
         options: dict | None = None) -> AIResult:
    return chat_call(_spec(), system=system, messages=messages, schema=schema, documents=documents,
                     citations=citations, options=options)
