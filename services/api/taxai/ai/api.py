"""AI governance endpoints: routing table (AI-12), privacy/consent/retention settings and usage (F-052)."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from taxai import audit
from taxai.ai import routing
from taxai.config import get_settings
from taxai.deps import Ctx, ctx
from taxai.models import Firm, UsageEvent

router = APIRouter(tags=["ai"])

DATA_HANDLING = {
    "what_is_sent": "Only the minimum text a task needs (retrieved pages, evidence rows). PAN, Aadhaar, GSTIN, "
                    "account numbers, e-mail addresses and phone numbers are replaced by placeholders before any "
                    "text leaves the platform and restored only in the answer shown to your users.",
    "training": "Firm data is never used to train models. Anthropic does not train on API inputs/outputs under its "
                "commercial terms; local and offline routes never leave your infrastructure.",
    "logging": "AI calls are logged as metadata only (task, route, model, token counts, cost, latency, redaction "
               "count). Prompts, document text and answers are never written to logs or usage records.",
    "storage": "AI drafts (explanations, memos, suggestions, outreach drafts) are stored with the engagement they "
               "belong to and are deleted with it. Every draft is labelled AI draft until a person approves it.",
    "provider_retention": {
        "anthropic": "Per Anthropic commercial API terms: inputs/outputs retained for a limited period for "
                     "trust & safety then deleted; zero-data-retention available by agreement. Confirm the "
                     "contract in place before enabling (see docs/open-items/ai.md).",
        "local": "Determined by the self-hosted deployment (no third party).",
        "offline": "Nothing leaves the application process.",
    },
    "deletion": "Deleting a document or engagement deletes its pages, extracted data and AI drafts (cascade). Usage "
                "metadata contains no content and is kept for billing for the firm's retention period.",
    "consent": "Third-party cloud routes are used only after a firm admin accepts the AI processing terms. "
               "Without consent, only local/offline routes run.",
    "access": "AI features are available to firm staff according to role; client-portal users cannot call "
              "AI endpoints except where explicitly documented. Retrieval is limited to one engagement.",
}


def _policy(c: Ctx) -> routing.FirmPolicy:
    return routing.load_policy(c.db, c.firm_id)


def _forced_offline() -> bool:
    return get_settings().ai_provider == "offline"


def _save(c: Ctx, updates: dict, action: str, reason: str | None = None) -> dict:
    f = c.db.get(Firm, c.firm_id)
    before = {k: f.settings.get(k) for k in updates}
    f.settings = {**f.settings, **updates}
    audit.record(c.db, c.firm_id, c.user_id, action, "firm", f.id, before=before, after=updates,
                 **({"reason": reason} if reason else {}))
    return f.settings


# ---------------------------------------------------------------- settings / consent / retention

@router.get("/ai/settings")
def get_ai_settings(c: Ctx = Depends(ctx)):
    c.require("read")
    p = _policy(c)
    f = c.db.get(Firm, c.firm_id)
    return {
        "ai_enabled": p.ai_enabled,
        "allowed_providers": p.allowed,
        "consent": p.consent or {"accepted": False},
        "consent_version": routing.CONSENT_VERSION,
        "retention_days": f.settings.get("retention_days"),
        "forced_offline": _forced_offline(),
        "data_handling": DATA_HANDLING,
        "providers": routing.PROVIDERS,
    }


class AISettingsIn(BaseModel):
    ai_enabled: bool | None = None
    allowed_providers: list[str] | None = None
    accept_terms: bool | None = None  # true records consent, false withdraws it
    consent_version: str | None = None


@router.put("/ai/settings")
def put_ai_settings(body: AISettingsIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    updates: dict = {}
    if body.ai_enabled is not None:
        updates["ai_enabled"] = body.ai_enabled
    if body.allowed_providers is not None:
        unknown = [p for p in body.allowed_providers if p not in routing.PROVIDERS]
        if unknown:
            raise HTTPException(422, f"unknown providers: {unknown}")
        updates["allowed_ai_routes"] = sorted(set(body.allowed_providers) | {"offline"})
    if body.accept_terms is not None:
        if body.accept_terms and body.consent_version != routing.CONSENT_VERSION:
            raise HTTPException(422, f"consent_version must be '{routing.CONSENT_VERSION}'")
        updates["ai_consent"] = {"accepted": bool(body.accept_terms), "version": routing.CONSENT_VERSION,
                                 "by": str(c.user_id), "at": datetime.now(timezone.utc).isoformat()}
    if updates:
        _save(c, updates, "ai.settings_changed")
    return get_ai_settings(c)


# ---------------------------------------------------------------- routing table (AI-12)

@router.get("/ai/routes")
def get_routes(c: Ctx = Depends(ctx)):
    c.require("read")
    return routing.table(_policy(c), _forced_offline())


class TaskRouteIn(BaseModel):
    routes: list[str] = Field(min_length=1)
    eval_scores: dict[str, float] | None = None


class RoutesIn(BaseModel):
    tasks: dict[str, TaskRouteIn]
    reason: str = Field(min_length=3, max_length=1000)


@router.put("/ai/routes")
def put_routes(body: RoutesIn, c: Ctx = Depends(ctx)):
    """Route changes need eval evidence + approval: admin only, reason required, new primary route must have an
    eval score, and every route must be an approved provider (no transmission to unapproved providers)."""
    c.require("admin")
    p = _policy(c)
    routes = dict(p.routes)
    scores = {k: dict(v) for k, v in p.eval_scores.items()}
    for task, tr in body.tasks.items():
        if len(task) > 40 or not task.replace("_", "").isalnum():
            raise HTTPException(422, f"invalid task name '{task}'")
        bad = [r for r in tr.routes if r not in routing.PROVIDERS]
        if bad:
            raise HTTPException(422, f"{task}: unknown providers {bad}")
        unapproved = [r for r in tr.routes if r not in p.allowed and r != "offline"]
        if unapproved:
            raise HTTPException(422, f"{task}: providers not on the firm allowlist {unapproved}")
        if len(set(tr.routes)) != len(tr.routes):
            raise HTTPException(422, f"{task}: duplicate routes")
        for r, s in (tr.eval_scores or {}).items():
            if r not in tr.routes or not 0.0 <= s <= 1.0:
                raise HTTPException(422, f"{task}: eval score for '{r}' must be 0..1 and for a listed route")
        task_scores = {**scores.get(task, {}), **(tr.eval_scores or {})}
        old_primary = routing.routes_for(p, task)[0]
        if tr.routes[0] != old_primary and task_scores.get(tr.routes[0]) is None:
            raise HTTPException(422, f"{task}: changing the primary route to '{tr.routes[0]}' requires an eval score")
        routes[task] = list(tr.routes)
        scores[task] = task_scores
    _save(c, {"ai_routes": routes, "ai_eval_scores": scores}, "ai.routes_changed", reason=body.reason)
    return routing.table(_policy(c), _forced_offline())


# ---------------------------------------------------------------- usage / metering

@router.get("/ai/usage")
def usage(days: int = 30, c: Ctx = Depends(ctx)):
    c.require("read")
    since = datetime.now(timezone.utc) - timedelta(days=max(1, min(days, 366)))
    rows = list(c.db.scalars(select(UsageEvent).where(UsageEvent.kind == "ai_call", UsageEvent.at >= since)
                             .order_by(UsageEvent.at.desc())))
    totals = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_micros": 0}
    by_task: dict[str, dict] = {}
    by_route: dict[str, dict] = {}
    for u in rows:
        ref = u.ref or {}
        for bucket in (totals, by_task.setdefault(ref.get("task") or "?", dict.fromkeys(totals, 0)),
                       by_route.setdefault(ref.get("route") or "?", dict.fromkeys(totals, 0))):
            bucket["calls"] += u.quantity
            bucket["input_tokens"] += int(ref.get("input_tokens") or 0)
            bucket["output_tokens"] += int(ref.get("output_tokens") or 0)
            bucket["cost_micros"] += int(u.cost_micros or 0)
    recent = [{"at": u.at.isoformat(), "task": (u.ref or {}).get("task"), "route": (u.ref or {}).get("route"),
               "model": (u.ref or {}).get("model"), "input_tokens": (u.ref or {}).get("input_tokens"),
               "output_tokens": (u.ref or {}).get("output_tokens"), "cost_micros": u.cost_micros,
               "latency_ms": (u.ref or {}).get("latency_ms"), "redactions": (u.ref or {}).get("redactions")}
              for u in rows[:50]]
    return {"since": since.isoformat(), "totals": totals, "by_task": by_task, "by_route": by_route,
            "recent": recent, "pricing": {"anthropic": routing.PROVIDERS["anthropic"]["cost"]}}
