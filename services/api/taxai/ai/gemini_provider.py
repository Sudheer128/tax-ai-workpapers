"""Google Gemini route (AI-12) via Gemini's OpenAI-compatible chat-completions endpoint.

Shares request/response handling with the Mistral route (`mistral_provider.chat_call`): numbered
documents with `[n]` marker citations, json_schema structured output with a JSON-mode retry, text only.
Free-tier keys come from Google AI Studio; free-tier traffic may be used by Google, so synthetic data only.
"""
import httpx

from taxai.ai.gateway import AIResult
from taxai.ai.mistral_provider import ChatSpec, chat_call
from taxai.ai.settings import ai_settings


def _http() -> httpx.Client:
    return httpx.Client(timeout=ai_settings().gemini_timeout_s)


def _spec() -> ChatSpec:
    s = ai_settings()
    return ChatSpec("gemini", "Gemini", s.gemini_api_key, s.gemini_model, s.gemini_api_url, lambda: _http())


def call(*, firm_id, task, system, messages, schema=None, documents=None, citations=False, db=None,
         options: dict | None = None) -> AIResult:
    return chat_call(_spec(), system=system, messages=messages, schema=schema, documents=documents,
                     citations=citations, options=options)
