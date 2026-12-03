"""Single entry point for every AI call (F-052, AI-12).

Responsibilities: per-firm AI switch, provider allowlist + consent, routing table per task
(AI-12), redaction of identifiers before data leaves the process, restore after, usage/cost
metering, metadata-only logging, refusal handling.

Callers must treat results as drafts and must never take money values from them
without matching them back to document evidence.

Stable public interface: `complete()`, `AIResult`, `AIUnavailable`, `register_offline`,
`register_provider`, `redact`, `restore`. Everything else is internal to the AI module.
"""
import inspect
import logging
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from taxai.config import get_settings

log = logging.getLogger("taxai.ai")


class AIUnavailable(Exception):
    """AI disabled for the firm, provider not configured, or provider refused."""


class AIDisabled(AIUnavailable):
    """The firm switched AI processing off (F-052)."""


class AIRefused(AIUnavailable):
    """The provider declined the request (stop_reason == "refusal")."""


class AIProviderError(AIUnavailable):
    """A provider call failed (network, rate limit, server error, bad config). The gateway tries the next route."""

    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class AIResult:
    text: str = ""
    data: dict | list | None = None  # parsed structured output when a schema was given
    citations: list[dict] = field(default_factory=list)
    model: str = ""
    route: str = ""
    usage: dict = field(default_factory=dict)
    refused: bool = False


# ---------------------------------------------------------------- redaction

_PATTERNS = [
    ("PAN", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")),
    ("AADHAAR", re.compile(r"\b[2-9][0-9]{3}\s?[0-9]{4}\s?[0-9]{4}\b")),
    ("GSTIN", re.compile(r"\b[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")),
    ("ACCOUNT", re.compile(r"\b[0-9]{9,18}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9][0-9]{9}(?!\d)")),
]


class Redactor:
    """Redacts many strings with ONE placeholder mapping, so placeholders never collide within a request."""

    def __init__(self):
        self.mapping: dict[str, str] = {}
        self._reverse: dict[str, str] = {}

    def text(self, text: str) -> str:
        if not text:
            return text
        for label, pat in _PATTERNS:
            def sub(m, label=label):
                v = m.group(0)
                if v not in self._reverse:
                    self._reverse[v] = f"[{label}_{len(self._reverse) + 1}]"
                    self.mapping[self._reverse[v]] = v
                return self._reverse[v]
            text = pat.sub(sub, text)
        return text

    def restore(self, value):
        """Restore placeholders inside str / list / dict values (recursively)."""
        if isinstance(value, str):
            return restore(value, self.mapping)
        if isinstance(value, list):
            return [self.restore(v) for v in value]
        if isinstance(value, dict):
            return {k: self.restore(v) for k, v in value.items()}
        return value

    def block(self, b):
        """Redact one content block. Returns (block, unredactable: bool)."""
        if isinstance(b, str):
            return self.text(b), False
        if not isinstance(b, dict):
            return b, False
        b = dict(b)
        t = b.get("type")
        if t == "text":
            b["text"] = self.text(b.get("text", ""))
            return b, False
        if t == "document":
            for k in ("title", "context"):
                if isinstance(b.get(k), str):
                    b[k] = self.text(b[k])
            src = dict(b.get("source") or {})
            if src.get("type") == "text":
                src["data"] = self.text(src.get("data", ""))
                b["source"] = src
                return b, False
            if src.get("type") == "content":
                src["content"] = [self.block(x)[0] for x in src.get("content", [])]
                b["source"] = src
                return b, False
            return b, True  # base64 PDF / file: cannot be text-redacted
        if t == "image":
            return b, True
        return b, False


def redact(text: str) -> tuple[str, dict[str, str]]:
    """Replace identifiers with stable placeholders; returns (redacted_text, placeholder->original)."""
    r = Redactor()
    return r.text(text), r.mapping


def restore(text: str, mapping: dict[str, str]) -> str:
    for ph, v in mapping.items():
        text = text.replace(ph, v)
    return text


def _redact_payload(system: str, messages: list[dict], documents: list[dict] | None):
    r = Redactor()
    unredactable = 0
    out_msgs = []
    for m in messages:
        m = dict(m)
        c = m.get("content")
        if isinstance(c, str):
            m["content"] = r.text(c)
        elif isinstance(c, list):
            blocks = []
            for b in c:
                nb, bad = r.block(b)
                unredactable += bad
                blocks.append(nb)
            m["content"] = blocks
        out_msgs.append(m)
    out_docs = None
    if documents is not None:
        out_docs = []
        for d in documents:
            nd, bad = r.block(d)
            unredactable += bad
            out_docs.append(nd)
    return r, r.text(system or ""), out_msgs, out_docs, unredactable


# ---------------------------------------------------------------- providers

_offline: dict[str, Callable[..., AIResult]] = {}
_providers: dict[str, Callable[..., AIResult]] = {}
_builtins_loaded = False


def register_offline(task: str, fn: Callable[..., AIResult]) -> None:
    """Deterministic stand-in used in tests/offline mode: fn(system, messages, schema, documents) -> AIResult."""
    _offline[task] = fn


def register_provider(name: str, fn: Callable[..., AIResult]) -> None:
    _providers[name] = fn


def _load_builtin_providers() -> None:
    global _builtins_loaded
    if _builtins_loaded:
        return
    from taxai.ai import anthropic_provider, gemini_provider, local_provider, mistral_provider
    _providers.setdefault("anthropic", anthropic_provider.call)
    _providers.setdefault("mistral", mistral_provider.call)
    _providers.setdefault("gemini", gemini_provider.call)
    _providers.setdefault("local", local_provider.call)
    _builtins_loaded = True


def _offline_provider(task, system, messages, schema, documents, citations) -> AIResult:
    fn = _offline.get(task)
    if fn is None:
        raise AIUnavailable(f"no offline handler for task '{task}'")
    res = fn(system=system, messages=messages, schema=schema, documents=documents)
    res.route = res.route or "offline"
    res.model = res.model or "offline-deterministic"
    return res


def _call_provider(fn, **kw) -> AIResult:
    params = inspect.signature(fn).parameters
    if "options" not in params and not any(p.kind == p.VAR_KEYWORD for p in params.values()):
        kw.pop("options", None)  # providers registered with the original signature
    return fn(**kw)


def _firm_ai_enabled(db, firm_id) -> bool:
    if db is None:
        return True
    from taxai.models import Firm
    f = db.get(Firm, firm_id)
    return bool(f is None or f.settings.get("ai_enabled", True))


def complete(firm_id: uuid.UUID, task: str, *, system: str, messages: list[dict], schema: dict | None = None,
             documents: list[dict] | None = None, citations: bool = False, db=None,
             effort: str | None = None, max_tokens: int | None = None) -> AIResult:
    """Run one AI task through the firm's approved routes.

    `documents` are content blocks (text documents are redacted here before leaving the process).
    Routes are tried in the order of the routing table (AI-12); a route is skipped when it is not
    on the firm allowlist, lacks consent, is not configured, or fails. Offline handlers run in-process.
    """
    from taxai.ai import routing
    from taxai.registry import import_all
    import_all()
    _load_builtin_providers()
    policy = routing.load_policy(db, firm_id)
    if not policy.ai_enabled:
        raise AIDisabled("AI is disabled for this firm")
    forced_offline = get_settings().ai_provider == "offline"
    cfg = routing.task_config(policy, task)
    plan = routing.plan_routes(policy, task, forced_offline=forced_offline)
    options = {"effort": effort or cfg["effort"], "max_tokens": max_tokens or cfg["max_tokens"],
               "stream": cfg["stream"]}
    attempts: list[dict] = list(plan.skipped)
    for route in plan.routes:
        t0 = time.perf_counter()
        redactions = unredactable = 0
        try:
            if route == "offline":
                res = _offline_provider(task, system, messages, schema, documents, citations)
            else:
                fn = _providers.get(route)
                if fn is None:
                    attempts.append({"route": route, "outcome": "not_registered"})
                    continue
                red, r_system, r_msgs, r_docs, unredactable = _redact_payload(system, messages, documents)
                redactions = len(red.mapping)
                res = _call_provider(fn, firm_id=firm_id, task=task, system=r_system, messages=r_msgs, schema=schema,
                                     documents=r_docs, citations=citations, db=db, options=options)
                res.text = red.restore(res.text or "")
                res.data = red.restore(res.data)
                res.citations = red.restore(res.citations or [])
        except AIDisabled:
            raise
        except AIUnavailable as e:
            attempts.append({"route": route, "outcome": type(e).__name__})
            log.warning("ai_route_failed task=%s route=%s error=%s", task, route, type(e).__name__)
            continue
        res.route = res.route or route
        latency_ms = int((time.perf_counter() - t0) * 1000)
        meta = {"latency_ms": latency_ms, "redactions": redactions, "unredactable_blocks": unredactable,
                "attempts": attempts, "refused": bool(res.refused)}
        _meter(db, firm_id, task, res, meta)
        # Metadata only: never prompt, document or answer content (F-052).
        log.info("ai_call task=%s route=%s model=%s in=%s out=%s cost_micros=%s ms=%s redactions=%s refused=%s",
                 task, res.route, res.model, res.usage.get("input_tokens"), res.usage.get("output_tokens"),
                 res.usage.get("cost_micros", 0), latency_ms, redactions, bool(res.refused))
        if res.refused:
            raise AIRefused("AI provider declined this request")
        return res
    tried = ", ".join(f"{a['route']}:{a['outcome']}" for a in attempts) or "none"
    raise AIUnavailable(f"no approved AI route available for task '{task}' (tried {tried})")


def _meter(db, firm_id, task, res: AIResult, meta: dict | None = None) -> None:
    if db is None:
        return
    from taxai.models import UsageEvent
    db.add(UsageEvent(firm_id=firm_id, kind="ai_call", quantity=1,
                      cost_micros=int(res.usage.get("cost_micros", 0)),
                      ref={"task": task, "route": res.route, "model": res.model,
                           "input_tokens": res.usage.get("input_tokens"), "output_tokens": res.usage.get("output_tokens"),
                           **(meta or {})}))
