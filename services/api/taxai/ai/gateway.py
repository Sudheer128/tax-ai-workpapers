"""Single entry point for every AI call (F-052).

Responsibilities: per-firm AI switch, provider allowlist/routing (AI-12), redaction of
identifiers before data leaves the platform, usage/cost metering, refusal handling.
Callers must treat results as drafts and must never take money values from them
without matching them back to document evidence.

Interface is stable; the AI module owner extends providers/routing behind it.
"""
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from taxai.config import get_settings


class AIUnavailable(Exception):
    """AI disabled for the firm, provider not configured, or provider refused."""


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


def redact(text: str) -> tuple[str, dict[str, str]]:
    """Replace identifiers with stable placeholders; returns (redacted_text, placeholder->original)."""
    mapping: dict[str, str] = {}
    reverse: dict[str, str] = {}
    for label, pat in _PATTERNS:
        def sub(m, label=label):
            v = m.group(0)
            if v not in reverse:
                reverse[v] = f"[{label}_{len(reverse) + 1}]"
                mapping[reverse[v]] = v
            return reverse[v]
        text = pat.sub(sub, text)
    return text, mapping


def restore(text: str, mapping: dict[str, str]) -> str:
    for ph, v in mapping.items():
        text = text.replace(ph, v)
    return text


# ---------------------------------------------------------------- providers

_offline: dict[str, Callable[..., AIResult]] = {}
_providers: dict[str, Callable[..., AIResult]] = {}


def register_offline(task: str, fn: Callable[..., AIResult]) -> None:
    """Deterministic stand-in used in tests/offline mode: fn(system, messages, schema, documents) -> AIResult."""
    _offline[task] = fn


def register_provider(name: str, fn: Callable[..., AIResult]) -> None:
    _providers[name] = fn


def _offline_provider(task, system, messages, schema, documents, citations) -> AIResult:
    fn = _offline.get(task)
    if fn is None:
        raise AIUnavailable(f"no offline handler for task '{task}'")
    res = fn(system=system, messages=messages, schema=schema, documents=documents)
    res.route = res.route or "offline"
    return res


def _firm_ai_enabled(db, firm_id) -> bool:
    if db is None:
        return True
    from taxai.models import Firm
    f = db.get(Firm, firm_id)
    return bool(f is None or f.settings.get("ai_enabled", True))


def complete(firm_id: uuid.UUID, task: str, *, system: str, messages: list[dict], schema: dict | None = None,
             documents: list[dict] | None = None, citations: bool = False, db=None) -> AIResult:
    """Run one AI task. `documents` are content blocks (already redacted by the caller if text)."""
    from taxai.registry import import_all
    import_all()
    if not _firm_ai_enabled(db, firm_id):
        raise AIUnavailable("AI is disabled for this firm")
    provider = get_settings().ai_provider
    if provider == "offline":
        res = _offline_provider(task, system, messages, schema, documents, citations)
    else:
        fn = _providers.get(provider)
        if fn is None:
            raise AIUnavailable(f"AI provider '{provider}' not available")
        res = fn(firm_id=firm_id, task=task, system=system, messages=messages, schema=schema,
                 documents=documents, citations=citations, db=db)
    if res.refused:
        raise AIUnavailable("AI provider declined this request")
    _meter(db, firm_id, task, res)
    return res


def _meter(db, firm_id, task, res: AIResult) -> None:
    if db is None:
        return
    from taxai.models import UsageEvent
    db.add(UsageEvent(firm_id=firm_id, kind="ai_call", quantity=1,
                      cost_micros=int(res.usage.get("cost_micros", 0)),
                      ref={"task": task, "route": res.route, "model": res.model,
                           "input_tokens": res.usage.get("input_tokens"), "output_tokens": res.usage.get("output_tokens")}))
