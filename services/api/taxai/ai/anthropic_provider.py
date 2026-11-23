"""Anthropic Claude provider (official `anthropic` SDK).

Request shape (per the Claude API skill docs):
- model from settings (default `claude-opus-5-5`); adaptive thinking is always on for this model,
  so `thinking` is omitted; never budget_tokens, prefill, or forced tool_choice.
- `output_config.effort` set explicitly per task (routing table).
- structured outputs via `output_config.format` (json_schema) for schema tasks.
- native document citations (`citations: {enabled: true}` on document blocks) for Ask / research.
  Citations are incompatible with `output_config.format`, so a request never carries both.
- server-side refusal fallback: beta endpoint with `betas=["server-side-fallback-2026-07-01"]`
  and `fallbacks="default"`.
- streaming (`client.beta.messages.stream(...).get_final_message()`) for long outputs.
- `stop_reason == "refusal"` -> AIResult(refused=True).
- cost: $4 / $20 per million input / output tokens -> cost_micros.
"""
import json
import logging

from taxai.ai.gateway import AIProviderError, AIResult
from taxai.ai.settings import ai_settings
from taxai.config import get_settings

log = logging.getLogger("taxai.ai.anthropic")

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# USD micros per token: $4/M input = 4 micros/token, $20/M output = 20 micros/token.
INPUT_MICROS_PER_TOKEN = 4
OUTPUT_MICROS_PER_TOKEN = 20
CACHE_WRITE_MULT = 1.25
CACHE_READ_MULT = 0.1
STREAM_THRESHOLD_TOKENS = 16000
EFFORTS = {"low", "medium", "high", "xhigh", "max"}

_client = None


def _make_client():
    import anthropic
    key = get_settings().anthropic_api_key
    if not key:
        raise AIProviderError("Anthropic API key not configured", retryable=False)
    s = ai_settings()
    return anthropic.Anthropic(api_key=key, timeout=s.anthropic_timeout_s, max_retries=s.anthropic_max_retries)


def client():
    global _client
    if _client is None:
        _client = _make_client()
    return _client


def _strict(schema):
    """Structured outputs require `additionalProperties: false` on every object."""
    if isinstance(schema, dict):
        out = {k: _strict(v) for k, v in schema.items()}
        if out.get("type") == "object":
            out.setdefault("additionalProperties", False)
            if "properties" in out:
                out.setdefault("required", list(out["properties"]))
        return out
    if isinstance(schema, list):
        return [_strict(v) for v in schema]
    return schema


def _doc_block(d: dict, citations: bool) -> dict:
    d = dict(d)
    if d.get("type") == "document":
        if citations:
            d["citations"] = {"enabled": True}
        else:
            d.pop("citations", None)
    return d


def build_request(*, task: str, system: str, messages: list[dict], schema: dict | None,
                  documents: list[dict] | None, citations: bool, options: dict) -> dict:
    """Pure function: the exact kwargs passed to `client.beta.messages.create/stream`."""
    effort = options.get("effort") or "medium"
    if effort not in EFFORTS:
        raise AIProviderError(f"invalid effort '{effort}'", retryable=False)
    msgs = [dict(m) for m in messages]
    if documents:
        idx = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=None)
        if idx is None:
            msgs.append({"role": "user", "content": []})
            idx = len(msgs) - 1
        content = msgs[idx].get("content")
        content = [{"type": "text", "text": content}] if isinstance(content, str) else list(content or [])
        # Documents first, question after (recommended ordering for long-context + citations).
        msgs[idx]["content"] = [_doc_block(d, citations) for d in documents] + content
    if msgs and msgs[-1].get("role") == "assistant":
        raise AIProviderError("assistant prefill is not supported on this model", retryable=False)
    output_config: dict = {"effort": effort}
    if schema is not None:
        if citations:
            raise AIProviderError("citations cannot be combined with structured output", retryable=False)
        output_config["format"] = {"type": "json_schema", "schema": _strict(schema)}
    req = {
        "model": get_settings().ai_model,
        "max_tokens": int(options.get("max_tokens") or 8000),
        "messages": msgs,
        "output_config": output_config,
        "betas": [FALLBACK_BETA],
        "fallbacks": "default",
    }
    if system:
        req["system"] = system
    return req


def _usage(msg) -> dict:
    u = getattr(msg, "usage", None)
    if u is None:
        return {"input_tokens": 0, "output_tokens": 0, "cost_micros": 0}
    iters = getattr(u, "iterations", None) or []
    if iters:  # per-attempt source of truth when a fallback ran
        inp = sum(int(getattr(i, "input_tokens", 0) or 0) for i in iters)
        out = sum(int(getattr(i, "output_tokens", 0) or 0) for i in iters)
        fallback = any(getattr(i, "type", "") == "fallback_message" for i in iters)
    else:
        inp, out, fallback = int(u.input_tokens or 0), int(u.output_tokens or 0), False
    cw = int(getattr(u, "cache_creation_input_tokens", 0) or 0)
    cr = int(getattr(u, "cache_read_input_tokens", 0) or 0)
    cost = inp * INPUT_MICROS_PER_TOKEN + out * OUTPUT_MICROS_PER_TOKEN \
        + round(cw * INPUT_MICROS_PER_TOKEN * CACHE_WRITE_MULT) + round(cr * INPUT_MICROS_PER_TOKEN * CACHE_READ_MULT)
    return {"input_tokens": inp, "output_tokens": out, "cache_write_tokens": cw, "cache_read_tokens": cr,
            "cost_micros": int(cost), "fallback_used": fallback}


def parse_response(msg, schema: dict | None) -> AIResult:
    usage = _usage(msg)
    model = getattr(msg, "model", "") or ""
    if getattr(msg, "stop_reason", None) == "refusal":
        details = getattr(msg, "stop_details", None)
        usage["refusal_category"] = getattr(details, "category", None) if details else None
        return AIResult(refused=True, model=model, route="anthropic", usage=usage)
    parts, cites = [], []
    for block in msg.content or []:
        if getattr(block, "type", None) != "text":
            continue  # thinking / fallback marker blocks
        parts.append(block.text)
        for c in getattr(block, "citations", None) or []:
            cites.append({
                "type": getattr(c, "type", None),
                "document_index": getattr(c, "document_index", None),
                "document_title": getattr(c, "document_title", None),
                "cited_text": getattr(c, "cited_text", "") or "",
                "start": getattr(c, "start_char_index", getattr(c, "start_page_number", None)),
                "end": getattr(c, "end_char_index", getattr(c, "end_page_number", None)),
                "claim": block.text,
            })
    text = "".join(parts)
    data = None
    if schema is not None:
        if getattr(msg, "stop_reason", None) == "max_tokens":
            raise AIProviderError("structured output truncated (max_tokens)", retryable=False)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise AIProviderError(f"invalid structured output: {e}", retryable=False)
    return AIResult(text=text, data=data, citations=cites, model=model, route="anthropic", usage=usage)


def _send(req: dict, stream: bool):
    import anthropic
    c = client()
    try:
        if stream:
            with c.beta.messages.stream(**req) as s:
                return s.get_final_message()
        return c.beta.messages.create(**req)
    # Typed error chain, most specific first (subclasses before their bases).
    except anthropic.AuthenticationError:
        raise AIProviderError("Anthropic authentication failed", retryable=False)
    except anthropic.PermissionDeniedError:
        raise AIProviderError("Anthropic API key lacks permission", retryable=False)
    except anthropic.NotFoundError:
        raise AIProviderError("Anthropic model or endpoint not found", retryable=False)
    except anthropic.BadRequestError as e:
        raise AIProviderError(f"Anthropic rejected the request: {getattr(e, 'message', e)}", retryable=False)
    except anthropic.RateLimitError:
        raise AIProviderError("Anthropic rate limited", retryable=True)
    except anthropic.APIStatusError as e:
        raise AIProviderError(f"Anthropic API error {e.status_code}", retryable=e.status_code >= 500)
    except anthropic.APITimeoutError:
        raise AIProviderError("Anthropic request timed out", retryable=True)
    except anthropic.APIConnectionError:
        raise AIProviderError("Anthropic connection error", retryable=True)


def call(*, firm_id, task, system, messages, schema=None, documents=None, citations=False, db=None,
         options: dict | None = None) -> AIResult:
    options = dict(options or {})
    req = build_request(task=task, system=system, messages=messages, schema=schema, documents=documents,
                        citations=citations, options=options)
    stream = bool(options.get("stream")) or req["max_tokens"] > STREAM_THRESHOLD_TOKENS
    msg = _send(req, stream)
    res = parse_response(msg, schema)
    log.info("anthropic_call task=%s model=%s stop=%s request_id=%s", task, res.model,
             getattr(msg, "stop_reason", None), getattr(msg, "_request_id", None))
    return res
