"""Outbox: draft -> approved (by a person) -> sent | failed (F-043, AI-11).

Hard rule: `deliver()` refuses anything that has not been approved by a human (`approved_by`).
AI-drafted messages (`drafted_by_ai`) additionally cannot be approved by the system; only via the
approve endpoint by a user with review permission.
"""
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.messaging.adapters import Envelope, SendError, adapter_for, validate_recipient
from taxai.messaging.models import DeviceToken, OutboxDelivery
from taxai.models import OutboxMessage, utcnow


class NotApproved(Exception):
    pass


def draft(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID | None, *, channel: str, recipient: str, body: str,
          subject: str | None = None, engagement_id: uuid.UUID | None = None, drafted_by_ai: bool = False) -> OutboxMessage:
    """Create a draft. Other modules (e.g. AI outreach drafts) call this; it never sends."""
    try:
        validate_recipient(channel, recipient)
    except SendError as e:
        raise HTTPException(422, str(e))
    m = OutboxMessage(firm_id=firm_id, engagement_id=engagement_id, channel=channel, recipient=recipient,
                      subject=subject, body=body, drafted_by_ai=drafted_by_ai, status="draft")
    db.add(m)
    db.flush()
    audit.record(db, firm_id, actor_id, "outbox.drafted", "outbox_message", m.id,
                 after={"channel": channel, "drafted_by_ai": drafted_by_ai, "engagement_id": engagement_id})
    return m


def approve(db: Session, m: OutboxMessage, approver_id: uuid.UUID) -> OutboxMessage:
    if m.status not in ("draft", "failed"):
        raise HTTPException(409, f"cannot approve a message in status {m.status}")
    if approver_id is None:
        raise NotApproved("approval requires a person")
    m.status, m.approved_by = "approved", approver_id
    audit.record(db, m.firm_id, approver_id, "outbox.approved", "outbox_message", m.id)
    return m


def _expand(db: Session, m: OutboxMessage) -> list[str]:
    if m.channel == "push" and m.recipient.startswith("user:"):
        uid = uuid.UUID(m.recipient[5:])
        return [d.token for d in db.scalars(select(DeviceToken).where(DeviceToken.user_id == uid))]
    return [m.recipient]


def deliver(db: Session, m: OutboxMessage, actor_id: uuid.UUID | None) -> OutboxMessage:
    """Send one approved message through its channel adapter. Never sends drafts."""
    if m.status not in ("approved", "failed") or m.approved_by is None:
        raise NotApproved("message must be approved by a person before sending")
    attempt = (db.scalar(select(func.count()).select_from(OutboxDelivery).where(OutboxDelivery.message_id == m.id)) or 0) + 1
    adapter = adapter_for(m.channel)
    refs, errors = [], []
    for to in _expand(db, m):
        try:
            refs.append(adapter.send(Envelope(m.channel, to, m.body, m.subject,
                                              {"engagement_id": str(m.engagement_id) if m.engagement_id else None})))
        except SendError as e:
            errors.append(str(e))
    if not refs and not errors:
        errors.append("no registered devices for recipient")
    ok = bool(refs) and not errors
    m.status = "sent" if ok else "failed"
    m.sent_at = utcnow() if ok else None
    db.add(OutboxDelivery(firm_id=m.firm_id, message_id=m.id, attempt=attempt, status=m.status,
                          provider_ref=",".join(refs)[:200] or None, error="; ".join(errors)[:2000] or None))
    audit.record(db, m.firm_id, actor_id, f"outbox.{m.status}", "outbox_message", m.id,
                 after={"channel": m.channel, "attempt": attempt, "error": "; ".join(errors) or None})
    return m


def message_out(m: OutboxMessage, db: Session | None = None) -> dict:
    out = {"id": str(m.id), "engagement_id": str(m.engagement_id) if m.engagement_id else None, "channel": m.channel,
           "recipient": m.recipient, "subject": m.subject, "body": m.body, "status": m.status,
           "drafted_by_ai": m.drafted_by_ai, "draft": m.status == "draft",
           "approved_by": str(m.approved_by) if m.approved_by else None,
           "sent_at": m.sent_at.isoformat() if m.sent_at else None, "created_at": m.created_at.isoformat()}
    if db is not None:
        last = db.scalar(select(OutboxDelivery).where(OutboxDelivery.message_id == m.id)
                         .order_by(OutboxDelivery.attempt.desc()).limit(1))
        out["last_error"] = last.error if last else None
    return out


def notify_push(db: Session, firm_id: uuid.UUID, user_id: uuid.UUID, title: str, body: str,
                triggered_by: uuid.UUID) -> OutboxMessage | None:
    """Internal staff notification (mention / assignment) caused by a person's explicit action.
    Recorded in the outbox as approved by that person, then delivered to the user's devices."""
    if not db.scalar(select(func.count()).select_from(DeviceToken).where(DeviceToken.user_id == user_id)):
        return None
    m = OutboxMessage(firm_id=firm_id, channel="push", recipient=f"user:{user_id}", subject=title[:300], body=body,
                      drafted_by_ai=False, status="approved", approved_by=triggered_by)
    db.add(m)
    db.flush()
    audit.record(db, firm_id, triggered_by, "outbox.internal_notification", "outbox_message", m.id,
                 after={"channel": "push", "user_id": user_id})
    return deliver(db, m, triggered_by)
