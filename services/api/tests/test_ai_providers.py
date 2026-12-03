"""Anthropic provider request shape + response handling with a mocked SDK client; local route via MockTransport.

No network: the SDK client and the HTTP transport are replaced by fakes that record requests.
"""
import json
import uuid
from types import SimpleNamespace as NS

import anthropic
import httpx
import httpx2
import pytest

from taxai.ai import anthropic_provider as ap
from taxai.ai import gateway, gemini_provider, local_provider, mistral_provider
from taxai.ai.gateway import AIProviderError, AIRefused
from taxai.ai.settings import ai_settings
from taxai.config import get_settings
from taxai.db import tenant_session
from taxai.models import Firm


def _msg(text="Answer.", stop="end_turn", citations=None, usage=None, model="claude-opus-5-5"):
    blocks = [NS(type="thinking", thinking=""), NS(type="text", text=text, citations=citations)]
    return NS(content=blocks, stop_reason=stop, model=model, stop_details=None, _request_id="req_test",
              usage=usage or NS(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0,
                                cache_read_input_tokens=0, iterations=None))


class FakeStream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class FakeClient:
    def __init__(self, msg=None, error=None):
        self.created, self.streamed = [], []
        self.msg, self.error = msg or _msg(), error
        self.beta = NS(messages=NS(create=self._create, stream=self._stream))

    def _create(self, **kw):
        self.created.append(kw)
        if self.error:
            raise self.error
        return self.msg

    def _stream(self, **kw):
        self.streamed.append(kw)
        if self.error:
            raise self.error
        return FakeStream(self.msg)


@pytest.fixture
def fake(monkeypatch):
    c = FakeClient()
    monkeypatch.setattr(ap, "client", lambda: c)
    return c


def _call(task="classify", schema=None, documents=None, citations=False, **opt):
    options = {"effort": "low", "max_tokens": 2000, "stream": False, **opt}
    return ap.call(firm_id=uuid.uuid4(), task=task, system="sys", schema=schema, documents=documents,
                   citations=citations, messages=[{"role": "user", "content": "Classify this."}], options=options)


def _walk_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk_keys(v)


def test_request_shape_model_effort_fallback_and_no_forbidden_params(fake):
    _call()
    req = fake.created[0]
    assert req["model"] == "claude-opus-5-5"
    assert req["output_config"] == {"effort": "low"}
    assert req["betas"] == ["server-side-fallback-2026-07-01"] and req["fallbacks"] == "default"
    assert req["system"] == "sys" and req["messages"][-1]["role"] == "user"
    keys = set(_walk_keys(req))
    assert not keys & {"thinking", "budget_tokens", "tool_choice", "temperature"}


def test_structured_output_uses_output_config_format_strict_schema(fake):
    fake.msg = _msg(text=json.dumps({"doc_type": "form16", "confidence": 0.9}))
    schema = {"type": "object", "properties": {"doc_type": {"type": "string"}, "confidence": {"type": "number"}}}
    res = _call(schema=schema)
    fmt = fake.created[0]["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"]["additionalProperties"] is False
    assert fmt["schema"]["required"] == ["doc_type", "confidence"]
    assert fake.created[0]["output_config"]["effort"] == "low"
    assert res.data == {"doc_type": "form16", "confidence": 0.9}


def test_citations_on_documents_and_parsed_back(fake):
    cite = NS(type="char_location", document_index=0, document_title="form16.pdf - page 1",
              cited_text="TDS: 1,25,000.00", start_char_index=5, end_char_index=21)
    fake.msg = _msg(text="TDS was 1,25,000.00.", citations=[cite])
    doc = {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": "x TDS: 1,25,000.00"},
           "title": "form16.pdf - page 1"}
    res = _call(task="ask", documents=[doc], citations=True, effort="medium", stream=True, max_tokens=8000)
    req = fake.streamed[0]  # long-output task streams
    content = req["messages"][-1]["content"]
    assert content[0]["type"] == "document" and content[0]["citations"] == {"enabled": True}
    assert content[-1] == {"type": "text", "text": "Classify this."}  # question after the documents
    assert "format" not in req["output_config"] and req["output_config"]["effort"] == "medium"
    assert res.citations[0]["document_index"] == 0 and res.citations[0]["cited_text"] == "TDS: 1,25,000.00"
    assert res.citations[0]["claim"] == "TDS was 1,25,000.00." and res.text == "TDS was 1,25,000.00."


def test_citations_and_structured_output_never_combined(fake):
    with pytest.raises(AIProviderError):
        _call(schema={"type": "object", "properties": {}}, citations=True,
              documents=[{"type": "document", "source": {"type": "text", "data": "x"}}])
    assert fake.created == [] and fake.streamed == []


def test_prefill_rejected(fake):
    with pytest.raises(AIProviderError):
        ap.call(firm_id=uuid.uuid4(), task="explain", system="", schema=None, documents=None, citations=False,
                messages=[{"role": "user", "content": "q"}, {"role": "assistant", "content": "{"}], options={})


def test_streaming_for_long_outputs(fake):
    _call(task="memo", effort="high", max_tokens=32000, stream=False)
    assert fake.streamed and not fake.created  # max_tokens above threshold always streams
    assert fake.streamed[0]["output_config"]["effort"] == "high"


def test_refusal_maps_to_refused_result(fake):
    fake.msg = _msg(text="", stop="refusal")
    fake.msg.stop_details = NS(category="cyber", explanation="x")
    res = _call()
    assert res.refused is True and res.usage["refusal_category"] == "cyber" and res.text == ""


def test_cost_metering_4_and_20_dollars_per_million(fake):
    fake.msg = _msg(usage=NS(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=1000,
                             cache_read_input_tokens=1000, iterations=None))
    res = _call()
    # 1000*4 + 100*20 + 1000*4*1.25 + 1000*4*0.1 = 4000 + 2000 + 5000 + 400
    assert res.usage["cost_micros"] == 11400 and res.usage["input_tokens"] == 1000


def test_fallback_iterations_counted(fake):
    iters = [NS(type="message", input_tokens=500, output_tokens=0), NS(type="fallback_message", input_tokens=500,
                                                                     output_tokens=50)]
    fake.msg = _msg(usage=NS(input_tokens=500, output_tokens=50, cache_creation_input_tokens=0,
                             cache_read_input_tokens=0, iterations=iters))
    res = _call()
    assert res.usage["fallback_used"] is True and res.usage["input_tokens"] == 1000 and res.usage["output_tokens"] == 50


_REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize("err,retryable", [
    (anthropic.AuthenticationError("x", response=httpx2.Response(401, request=_REQ), body=None), False),
    (anthropic.BadRequestError("x", response=httpx2.Response(400, request=_REQ), body=None), False),
    (anthropic.RateLimitError("x", response=httpx2.Response(429, request=_REQ), body=None), True),
    (anthropic.InternalServerError("x", response=httpx2.Response(500, request=_REQ), body=None), True),
    (anthropic.APITimeoutError(request=_REQ), True),
    (anthropic.APIConnectionError(request=_REQ), True),
])
def test_typed_error_chain(fake, err, retryable):
    fake.error = err
    with pytest.raises(AIProviderError) as ei:
        _call()
    assert ei.value.retryable is retryable


def test_missing_api_key_is_provider_error(monkeypatch):
    monkeypatch.setattr(ap, "_client", None)
    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    with pytest.raises(AIProviderError):
        ap.client()


def _firm(settings):
    fid = uuid.uuid4()
    with tenant_session(fid) as db:
        db.add(Firm(id=fid, name="p", slug=f"p-{fid}", settings=settings))
    return fid


def test_gateway_end_to_end_with_real_provider_and_mock_sdk(test_database, fake, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_provider", "anthropic")
    monkeypatch.setitem(gateway._providers, "anthropic", ap.call)
    fid = _firm({"ai_consent": {"accepted": True}})
    fake.msg = _msg(text='{"t": "form16"}')
    with tenant_session(fid) as db:
        res = gateway.complete(fid, "classify", system="Classify", db=db,
                               messages=[{"role": "user", "content": "Doc for PAN ABCPK1234F"}],
                               schema={"type": "object", "properties": {"t": {"type": "string"}}})
    req = fake.created[0]
    assert "ABCPK1234F" not in json.dumps(req["messages"]) and req["output_config"]["effort"] == "low"
    assert res.route == "anthropic"
    fake.msg = _msg(stop="refusal")
    with tenant_session(fid) as db, pytest.raises(AIRefused):
        gateway.complete(fid, "explain", system="", db=db, messages=[{"role": "user", "content": "x"}])


def test_unconfigured_anthropic_falls_back_to_offline(test_database, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_provider", "anthropic")
    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    monkeypatch.setattr(ap, "_client", None)
    monkeypatch.setitem(gateway._providers, "anthropic", ap.call)
    fid = _firm({"ai_consent": {"accepted": True}})
    with tenant_session(fid) as db:
        res = gateway.complete(fid, "ask", system="", db=db, citations=True,
                               messages=[{"role": "user", "content": "Question: tds deducted"}],
                               documents=[{"type": "document", "source": {"type": "text", "data": "TDS deducted: 10,000"},
                                           "title": "d"}])
    assert res.route == "offline"


def test_local_provider_request_and_marker_citations(monkeypatch):
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"model": "llama3.1", "message": {"content": "TDS is 10,000 [1]."},
                                         "prompt_eval_count": 50, "eval_count": 7})
    monkeypatch.setattr(ai_settings(), "local_ai_url", "http://gpu.internal:11434")
    monkeypatch.setattr(local_provider, "_http", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    res = local_provider.call(firm_id=uuid.uuid4(), task="ask", system="sys", citations=True,
                              messages=[{"role": "user", "content": "Question: tds"}],
                              documents=[{"type": "document", "title": "d1",
                                          "source": {"type": "text", "data": "TDS deducted 10,000"}}])
    assert seen["url"] == "http://gpu.internal:11434/api/chat" and seen["body"]["stream"] is False
    assert "TDS deducted 10,000" in seen["body"]["messages"][0]["content"]
    assert res.text == "TDS is 10,000." and res.citations[0]["document_index"] == 0
    assert res.usage == {"input_tokens": 50, "output_tokens": 7, "cost_micros": 0} and res.route == "local"


def test_local_provider_unconfigured_or_down(monkeypatch):
    monkeypatch.setattr(ai_settings(), "local_ai_url", None)
    with pytest.raises(AIProviderError):
        local_provider.call(firm_id=uuid.uuid4(), task="x", system="", messages=[])
    monkeypatch.setattr(ai_settings(), "local_ai_url", "http://gpu.internal:11434")
    monkeypatch.setattr(local_provider, "_http", lambda: httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    with pytest.raises(AIProviderError) as ei:
        local_provider.call(firm_id=uuid.uuid4(), task="x", system="", messages=[])
    assert ei.value.retryable is True


def test_mistral_provider_request_schema_and_marker_citations(monkeypatch):
    seen = []

    def handler(request: httpx.Request):
        seen.append({"url": str(request.url), "auth": request.headers["authorization"], "body": json.loads(request.content)})
        return httpx.Response(200, json={"model": "mistral-large-2411", "choices": [
            {"message": {"content": '{"answer": "TDS is 10,000"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500}})
    monkeypatch.setattr(ai_settings(), "mistral_api_key", "test-key")
    monkeypatch.setattr(mistral_provider, "_http", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    res = mistral_provider.call(firm_id=uuid.uuid4(), task="explain", system="sys", schema=schema,
                                messages=[{"role": "user", "content": "Explain"}], options={"max_tokens": 900})
    req = seen[0]
    assert req["url"] == "https://api.mistral.ai/v1/chat/completions" and req["auth"] == "Bearer test-key"
    assert req["body"]["response_format"]["json_schema"]["schema"] == schema and req["body"]["max_tokens"] == 900
    assert res.data == {"answer": "TDS is 10,000"} and res.route == "mistral" and res.model == "mistral-large-2411"
    assert res.usage == {"input_tokens": 1000, "output_tokens": 500, "cost_micros": 2000 + 3000}


def test_mistral_schema_rejected_retries_in_json_mode_and_errors_are_typed(monkeypatch):
    calls = []

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        calls.append(body["response_format"]["type"])
        if body["response_format"]["type"] == "json_schema":
            return httpx.Response(400, json={"message": "unsupported schema"})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"a": 1}'}}], "usage": {}})
    monkeypatch.setattr(ai_settings(), "mistral_api_key", "test-key")
    monkeypatch.setattr(mistral_provider, "_http", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    res = mistral_provider.call(firm_id=uuid.uuid4(), task="coding", system="s", schema={"type": "object"},
                                messages=[{"role": "user", "content": "x"}])
    assert calls == ["json_schema", "json_object"] and res.data == {"a": 1}

    monkeypatch.setattr(mistral_provider, "_http", lambda: httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(401))))
    with pytest.raises(AIProviderError) as ei:
        mistral_provider.call(firm_id=uuid.uuid4(), task="ask", system="s", messages=[{"role": "user", "content": "x"}])
    assert ei.value.retryable is False
    monkeypatch.setattr(ai_settings(), "mistral_api_key", None)
    with pytest.raises(AIProviderError):
        mistral_provider.call(firm_id=uuid.uuid4(), task="ask", system="s", messages=[{"role": "user", "content": "x"}])


def test_gateway_uses_mistral_when_anthropic_is_not_configured(test_database, monkeypatch):
    monkeypatch.setattr(get_settings(), "ai_provider", "anthropic")
    monkeypatch.setattr(get_settings(), "anthropic_api_key", None)
    monkeypatch.setattr(ap, "_client", None)
    monkeypatch.setitem(gateway._providers, "anthropic", ap.call)
    monkeypatch.setitem(gateway._providers, "mistral", mistral_provider.call)
    monkeypatch.setattr(ai_settings(), "mistral_api_key", "test-key")
    sent = {}

    def handler(request: httpx.Request):
        sent["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "TDS for [PAN_1] is 10,000 [1]."}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    monkeypatch.setattr(mistral_provider, "_http", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    fid = _firm({"ai_consent": {"accepted": True}})
    with tenant_session(fid) as db:
        res = gateway.complete(fid, "ask", system="", db=db, citations=True,
                               messages=[{"role": "user", "content": "TDS for ABCDE1234F?"}],
                               documents=[{"type": "document", "source": {"type": "text", "data": "TDS deducted: 10,000"},
                                           "title": "d"}])
    assert res.route == "mistral" and res.citations and res.citations[0]["document_index"] == 0
    assert "ABCDE1234F" not in json.dumps(sent["body"])  # identifiers redacted before leaving the process


def test_gemini_provider_uses_openai_compatible_endpoint(monkeypatch):
    seen = {}

    def handler(request: httpx.Request):
        seen["url"], seen["auth"] = str(request.url), request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer": "ok"}'}}],
                                         "usage": {"prompt_tokens": 40, "completion_tokens": 6}})
    monkeypatch.setattr(ai_settings(), "gemini_api_key", "g-key")
    monkeypatch.setattr(gemini_provider, "_http", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    res = gemini_provider.call(firm_id=uuid.uuid4(), task="explain", system="s", schema={"type": "object"},
                               messages=[{"role": "user", "content": "x"}])
    assert seen["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert seen["auth"] == "Bearer g-key" and seen["body"]["model"] == ai_settings().gemini_model
    assert res.route == "gemini" and res.data == {"answer": "ok"}
    assert res.usage == {"input_tokens": 40, "output_tokens": 6, "cost_micros": 0}  # free tier
    monkeypatch.setattr(ai_settings(), "gemini_api_key", None)
    with pytest.raises(AIProviderError):
        gemini_provider.call(firm_id=uuid.uuid4(), task="ask", system="s", messages=[{"role": "user", "content": "x"}])


def test_marker_citations_are_per_sentence_without_markers():
    docs = [{"title": "a", "source": {"type": "text", "data": "A"}}, {"title": "b", "source": {"type": "text", "data": "B"}}]
    text, cites = local_provider.marker_citations("Deduction is 75,000 [1]. It applies from 2024-04-01 [2]. Uncited.", docs)
    assert text == "Deduction is 75,000. It applies from 2024-04-01. Uncited."
    assert [(c["document_index"], c["claim"]) for c in cites] == [
        (0, "Deduction is 75,000."), (1, "It applies from 2024-04-01.")]
