"""AI-12 vendor-neutral routing table + per-firm provider policy (F-052).

Policy lives in `firms.settings` (keys below); the routing table is a code default per task,
overridable per firm. A route is used only when the provider is on the firm allowlist and, for
external (third-party cloud) providers, the firm admin has recorded consent.

firms.settings keys used here:
  ai_enabled          bool  (core switch, default True)
  allowed_ai_routes   list[str]  provider allowlist, default DEFAULT_ALLOWED
  ai_routes           {task: [provider, ...]}  ordered routes (firm override)
  ai_eval_scores      {task: {provider: float}}  eval evidence used for route changes
  ai_consent          {accepted: bool, version, accepted_by, accepted_at}
"""
import uuid
from dataclasses import dataclass, field

from taxai.ai.settings import ai_settings

CONSENT_VERSION = "2026-11-v1"

# Provider metadata used to choose routes (quality / cost / latency / privacy). Eval scores are per task.
PROVIDERS: dict[str, dict] = {
    "anthropic": {
        "label": "Anthropic Claude API",
        "external": True,
        "quality": "high",
        "cost": {"input_usd_per_mtok": 4.0, "output_usd_per_mtok": 20.0},
        "latency": "seconds (streaming for long outputs)",
        "privacy": "Third-party cloud. Identifiers redacted before sending; API data not used for training "
                   "under Anthropic commercial terms; retention per contract (ZDR on request).",
        "citations": True,
    },
    "mistral": {
        "label": "Mistral La Plateforme API",
        "external": True,
        "quality": "medium-high (measure with evals)",
        "cost": {"input_usd_per_mtok": 2.0, "output_usd_per_mtok": 6.0, "note": "approximate list price; check Mistral pricing"},
        "latency": "seconds",
        "privacy": "Third-party cloud (EU). Identifiers redacted before sending; retention per Mistral terms.",
        "citations": False,
    },
    "gemini": {
        "label": "Google Gemini API",
        "external": True,
        "quality": "medium-high (measure with evals)",
        "cost": {"input_usd_per_mtok": 0.0, "output_usd_per_mtok": 0.0, "note": "free tier (rate-limited); paid tier is priced per model"},
        "latency": "seconds",
        "privacy": "Third-party cloud. Identifiers redacted before sending. Free-tier data may be used by Google: synthetic data only.",
        "citations": False,
    },
    "local": {
        "label": "Self-hosted model endpoint (Ollama-compatible)",
        "external": False,
        "quality": "medium (depends on model; measure with evals)",
        "cost": {"input_usd_per_mtok": 0.0, "output_usd_per_mtok": 0.0, "note": "infrastructure cost only"},
        "latency": "hardware dependent",
        "privacy": "Data stays in the deployment's own infrastructure.",
        "citations": False,
    },
    "offline": {
        "label": "Deterministic in-process rules (no model)",
        "external": False,
        "quality": "rule-based, evidence-only",
        "cost": {"input_usd_per_mtok": 0.0, "output_usd_per_mtok": 0.0},
        "latency": "milliseconds",
        "privacy": "Never leaves the application process.",
        "citations": True,
    },
}

# A route without a deployment key fails fast and the gateway moves to the next one.
DEFAULT_ALLOWED = ["anthropic", "mistral", "gemini", "offline"]
DEFAULT_ROUTES = ["anthropic", "mistral", "gemini", "offline"]

# Per task: effort (Claude output_config.effort), output budget, streaming.
TASKS: dict[str, dict] = {
    "classify": {"effort": "low", "max_tokens": 2000, "stream": False},
    "extract": {"effort": "medium", "max_tokens": 8000, "stream": False},
    "ocr_page": {"effort": "low", "max_tokens": 8000, "stream": False},
    "anomaly": {"effort": "low", "max_tokens": 4000, "stream": False},
    "explain": {"effort": "medium", "max_tokens": 8000, "stream": False},
    "ask": {"effort": "medium", "max_tokens": 8000, "stream": True},
    "memo": {"effort": "high", "max_tokens": 32000, "stream": True},
    "research": {"effort": "high", "max_tokens": 32000, "stream": True},
    "evidence_suggest": {"effort": "medium", "max_tokens": 8000, "stream": False},
    "checklist_advice": {"effort": "low", "max_tokens": 4000, "stream": False},
    "outreach": {"effort": "low", "max_tokens": 4000, "stream": False},
    "coding": {"effort": "low", "max_tokens": 8000, "stream": False},
    "scenario_explain": {"effort": "medium", "max_tokens": 8000, "stream": False},
    "template_compose": {"effort": "medium", "max_tokens": 16000, "stream": True},
}
DEFAULT_TASK = {"effort": "medium", "max_tokens": 8000, "stream": False}


@dataclass
class FirmPolicy:
    firm_id: uuid.UUID | None
    ai_enabled: bool = True
    allowed: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED))
    routes: dict[str, list[str]] = field(default_factory=dict)
    eval_scores: dict[str, dict[str, float]] = field(default_factory=dict)
    consent: dict = field(default_factory=dict)

    @property
    def consented(self) -> bool:
        return bool(self.consent.get("accepted"))


@dataclass
class RoutePlan:
    routes: list[str]
    skipped: list[dict]


def policy_from_settings(firm_id, settings: dict | None) -> FirmPolicy:
    s = settings or {}
    return FirmPolicy(
        firm_id=firm_id,
        ai_enabled=bool(s.get("ai_enabled", True)),
        allowed=list(s.get("allowed_ai_routes") or DEFAULT_ALLOWED),
        routes=dict(s.get("ai_routes") or {}),
        eval_scores=dict(s.get("ai_eval_scores") or {}),
        consent=dict(s.get("ai_consent") or {}),
    )


def load_policy(db, firm_id) -> FirmPolicy:
    from taxai.models import Firm
    if db is not None:
        f = db.get(Firm, firm_id)
        return policy_from_settings(firm_id, f.settings if f else {})
    from taxai.db import tenant_session
    with tenant_session(firm_id) as s:
        f = s.get(Firm, firm_id)
        return policy_from_settings(firm_id, dict(f.settings) if f else {})


def task_config(policy: FirmPolicy, task: str) -> dict:
    return dict(TASKS.get(task, DEFAULT_TASK))


def routes_for(policy: FirmPolicy, task: str) -> list[str]:
    return list(policy.routes.get(task) or DEFAULT_ROUTES)


def provider_available(name: str) -> bool:
    """Configured at deployment level (key / endpoint present)."""
    from taxai.config import get_settings
    if name == "anthropic":
        return bool(get_settings().anthropic_api_key)
    if name == "mistral":
        return bool(ai_settings().mistral_api_key)
    if name == "gemini":
        return bool(ai_settings().gemini_api_key)
    if name == "local":
        return bool(ai_settings().local_ai_url)
    return name == "offline"


def plan_routes(policy: FirmPolicy, task: str, forced_offline: bool = False) -> RoutePlan:
    """Ordered routes the gateway may use. Unapproved providers are never in the plan."""
    if forced_offline:
        return RoutePlan(["offline"], [{"route": r, "outcome": "forced_offline"}
                                       for r in routes_for(policy, task) if r != "offline"])
    routes, skipped = [], []
    for r in routes_for(policy, task):
        if r not in PROVIDERS:
            skipped.append({"route": r, "outcome": "unknown_provider"})
        elif r not in policy.allowed and r != "offline":
            skipped.append({"route": r, "outcome": "not_allowed"})
        elif PROVIDERS[r]["external"] and not policy.consented:
            skipped.append({"route": r, "outcome": "no_consent"})
        else:
            routes.append(r)
    return RoutePlan(routes, skipped)


def table(policy: FirmPolicy, forced_offline: bool) -> dict:
    tasks = {}
    for task in sorted(set(TASKS) | set(policy.routes)):
        cfg = task_config(policy, task)
        plan = plan_routes(policy, task, forced_offline)
        scores = policy.eval_scores.get(task, {})
        tasks[task] = {
            **cfg,
            "routes": [{"provider": r, "approved": r in plan.routes, "available": provider_available(r),
                        "eval_score": scores.get(r)} for r in routes_for(policy, task)],
            "effective_order": plan.routes,
        }
    return {"tasks": tasks, "providers": PROVIDERS, "allowed_providers": policy.allowed,
            "consent": policy.consent, "consent_version": CONSENT_VERSION, "forced_offline": forced_offline}
