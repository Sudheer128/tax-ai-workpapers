"""F-048 outbound webhooks: subscriptions, HMAC-signed deliveries, retries through taxai.jobs, delivery log.

Signature (Stripe-style):  X-TaxAI-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>
Receivers must recompute over the raw body and reject timestamps older than 5 minutes.
Retries: a failed attempt is logged, then the job raises so taxai.jobs re-queues it with exponential backoff
(up to taxai.jobs.MAX_ATTEMPTS). When attempts are exhausted the delivery is marked failed; it can be
redelivered manually.
"""
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import time
import uuid
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from taxai import audit
from taxai.db import tenant_session
from taxai.deps import Ctx
from taxai.integrations import config as icfg
from taxai.integrations.common import now
from taxai.integrations.models import WebhookDelivery, WebhookSubscription
from taxai.jobs import enqueue, handler
from taxai.security import decrypt_str, encrypt_str

log = logging.getLogger("taxai.integrations.webhooks")

EVENTS = {"document.processed", "recon.completed", "workpaper.status_changed", "ping"}
JOB = "integ_webhook_deliver"


class DeliveryFailed(Exception):
    pass


def validate_url(url: str) -> str:
    u = urlparse(url)
    allow_http = icfg.integ_settings().webhook_allow_http
    if u.scheme not in (("https", "http") if allow_http else ("https",)):
        raise HTTPException(422, "webhook url must use https")
    host = (u.hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".internal"):
        raise HTTPException(422, "webhook url must be a public host")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise HTTPException(422, "webhook url must not point to a private or reserved address")
    return url


def _resolve_public(url: str) -> None:
    """SSRF guard at send time (DNS may change after subscription). Skipped when a test transport is set."""
    if icfg._transport is not None:
        return
    host = urlparse(url).hostname
    for info in socket.getaddrinfo(host, None):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise DeliveryFailed(f"{host} resolves to a non-public address")


def sign(secret: str, ts: int, body: bytes) -> str:
    return hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


def verify(secret: str, header: str, body: bytes, tolerance: int = 300) -> bool:
    """Reference verifier (what a receiver does)."""
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    try:
        ts = int(parts["t"])
    except (KeyError, ValueError):
        return False
    if abs(time.time() - ts) > tolerance:
        return False
    return hmac.compare_digest(sign(secret, ts, body), parts.get("v1", ""))


def sub_out(s: WebhookSubscription) -> dict:
    return {"id": str(s.id), "url": s.url, "events": s.events, "description": s.description, "active": s.active,
            "created_at": s.created_at.isoformat()}


def delivery_out(d: WebhookDelivery) -> dict:
    return {"id": str(d.id), "subscription_id": str(d.subscription_id), "event_type": d.event_type,
            "event_id": d.event_id, "status": d.status, "attempts": d.attempts, "last_status_code": d.last_status_code,
            "last_error": d.last_error, "attempt_log": d.attempt_log, "payload": d.payload,
            "delivered_at": d.delivered_at.isoformat() if d.delivered_at else None, "created_at": d.created_at.isoformat()}


def create_subscription(c: Ctx, url: str, events: list[str], description: str | None) -> tuple[WebhookSubscription, str]:
    c.require("admin")
    bad = set(events) - EVENTS - {"*"}
    if not events or bad:
        raise HTTPException(422, f"events must be a non-empty subset of {sorted(EVENTS)} (or '*'); unknown {sorted(bad)}")
    secret = "whsec_" + secrets.token_urlsafe(32)
    s = WebhookSubscription(firm_id=c.firm_id, url=validate_url(url), events=sorted(set(events)),
                            secret_enc=encrypt_str(secret), description=description, created_by=c.user_id)
    c.db.add(s)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "webhook.created", "webhook_subscription", s.id,
                 after={"url": url, "events": s.events})
    return s, secret


def emit(db, firm_id: uuid.UUID, event_type: str, data: dict, only: uuid.UUID | None = None) -> list[WebhookDelivery]:
    """Create one delivery per matching subscription and enqueue it (dispatched after the caller commits)."""
    q = select(WebhookSubscription).where(WebhookSubscription.active.is_(True), WebhookSubscription.firm_id == firm_id)
    if only:
        q = q.where(WebhookSubscription.id == only)
    out = []
    for s in db.scalars(q):
        if event_type not in s.events and "*" not in s.events and only is None:
            continue
        event_id = "evt_" + uuid.uuid4().hex
        d = WebhookDelivery(firm_id=firm_id, subscription_id=s.id, event_type=event_type, event_id=event_id,
                            payload={"id": event_id, "type": event_type, "created_at": now().isoformat(),
                                     "firm_id": str(firm_id), "data": data})
        db.add(d)
        db.flush()
        enqueue(db, firm_id, JOB, str(d.id), {"delivery_id": str(d.id)})
        out.append(d)
    return out


def safe_emit(db, firm_id, event_type: str, data: dict) -> None:
    """Used from domain hooks: a webhook problem must never break the business transaction."""
    try:
        with db.begin_nested():
            emit(db, firm_id, event_type, data)
    except Exception:
        log.exception("could not enqueue webhook %s", event_type)


def _record_attempt(firm_id: uuid.UUID, delivery_id: uuid.UUID, entry: dict, status: str) -> None:
    with tenant_session(firm_id) as db:
        d = db.get(WebhookDelivery, delivery_id)
        d.attempts += 1
        d.attempt_log = [*(d.attempt_log or []), entry][-20:]
        d.last_status_code, d.last_error, d.status = entry.get("status_code"), entry.get("error"), status


@handler(JOB)
def deliver(db, firm_id, payload):
    d = db.get(WebhookDelivery, uuid.UUID(payload["delivery_id"]))
    if d is None or d.status == "delivered":
        return
    s = db.get(WebhookSubscription, d.subscription_id)
    if s is None or not s.active:
        d.status, d.last_error = "failed", "subscription disabled"
        return
    body = json.dumps(d.payload, separators=(",", ":"), sort_keys=True).encode()
    ts = int(time.time())
    headers = {"Content-Type": "application/json", "User-Agent": "TaxAI-Webhooks/1.0",
               "X-TaxAI-Event": d.event_type, "X-TaxAI-Delivery": str(d.id), "X-TaxAI-Event-Id": d.event_id,
               "X-TaxAI-Signature": f"t={ts},v1={sign(decrypt_str(s.secret_enc), ts, body)}"}
    started = time.monotonic()
    entry = {"at": now().isoformat(), "attempt": d.attempts + 1}
    try:
        _resolve_public(s.url)
        with icfg.http_client(icfg.integ_settings().webhook_timeout_seconds) as h:
            r = h.post(s.url, content=body, headers=headers)
        entry.update(status_code=r.status_code, duration_ms=int((time.monotonic() - started) * 1000))
        ok = 200 <= r.status_code < 300
        if not ok:
            entry["error"] = f"HTTP {r.status_code}"
    except (httpx.HTTPError, OSError, DeliveryFailed) as e:
        entry.update(error=f"{type(e).__name__}: {e}"[:500], duration_ms=int((time.monotonic() - started) * 1000))
        ok = False
    if ok:
        d.attempts += 1
        d.attempt_log = [*(d.attempt_log or []), entry][-20:]
        d.status, d.last_status_code, d.last_error, d.delivered_at = "delivered", entry["status_code"], None, now()
        return
    # Log the failed attempt durably, then raise so taxai.jobs schedules the retry with backoff.
    _record_attempt(firm_id, d.id, entry, "retrying")
    raise DeliveryFailed(entry["error"])


@handler(f"{JOB}:failed")
def deliver_failed(db, firm_id, payload):
    d = db.get(WebhookDelivery, uuid.UUID(payload["delivery_id"]))
    if d is not None and d.status != "delivered":
        d.status = "failed"


def redeliver(c: Ctx, d: WebhookDelivery) -> WebhookDelivery:
    c.require("admin")
    if d.status == "delivered":
        raise HTTPException(409, "delivery already succeeded")
    d.status = "pending"
    enqueue(c.db, c.firm_id, JOB, f"{d.id}:manual:{d.attempts}", {"delivery_id": str(d.id)})
    audit.record(c.db, c.firm_id, c.user_id, "webhook.redelivered", "webhook_delivery", d.id)
    return d

