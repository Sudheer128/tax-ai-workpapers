"""Outbox and device registration (F-043; mobile push)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from taxai import audit
from taxai.deps import Ctx, ctx
from taxai.messaging import service
from taxai.messaging.adapters import EXPO_RE
from taxai.messaging.models import DeviceToken
from taxai.models import OutboxMessage, utcnow
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["messaging"])


class DraftIn(BaseModel):
    channel: str
    recipient: str = Field(min_length=3, max_length=320)
    subject: str | None = Field(default=None, max_length=300)
    body: str = Field(min_length=1, max_length=10000)
    engagement_id: uuid.UUID | None = None


class DraftPatch(BaseModel):
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, min_length=1, max_length=10000)
    recipient: str | None = Field(default=None, max_length=320)


class DeviceIn(BaseModel):
    expo_push_token: str = Field(max_length=200)
    platform: str


def _get(c: Ctx, message_id: uuid.UUID) -> OutboxMessage:
    m = c.db.get(OutboxMessage, message_id)
    if not m:
        raise HTTPException(404, "message not found")
    if m.engagement_id:
        get_engagement(c, m.engagement_id)
    return m


@router.get("/outbox")
def list_outbox(status: str | None = None, engagement_id: uuid.UUID | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    q = select(OutboxMessage).order_by(OutboxMessage.created_at.desc())
    if status:
        q = q.where(OutboxMessage.status == status)
    if engagement_id:
        q = q.where(OutboxMessage.engagement_id == engagement_id)
    return [service.message_out(m, c.db) for m in c.db.scalars(q)]


@router.post("/outbox", status_code=201)
def create_draft(body: DraftIn, c: Ctx = Depends(ctx)):
    c.require("write")
    if body.engagement_id:
        get_engagement(c, body.engagement_id)
    m = service.draft(c.db, c.firm_id, c.user_id, **body.model_dump())
    return service.message_out(m, c.db)


@router.patch("/outbox/{message_id}")
def edit_draft(message_id: uuid.UUID, body: DraftPatch, c: Ctx = Depends(ctx)):
    c.require("write")
    m = _get(c, message_id)
    if m.status != "draft":
        raise HTTPException(409, "only drafts can be edited")
    before = service.message_out(m)
    for k in body.model_fields_set:
        if getattr(body, k) is not None:
            setattr(m, k, getattr(body, k))
    if "recipient" in body.model_fields_set:
        from taxai.messaging.adapters import SendError, validate_recipient
        try:
            validate_recipient(m.channel, m.recipient)
        except SendError as e:
            raise HTTPException(422, str(e))
    audit.record(c.db, c.firm_id, c.user_id, "outbox.edited", "outbox_message", m.id, before=before, after=service.message_out(m))
    return service.message_out(m, c.db)


@router.post("/outbox/{message_id}/approve")
def approve(message_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("review")
    m = _get(c, message_id)
    return service.message_out(service.approve(c.db, m, c.user_id), c.db)


@router.post("/outbox/{message_id}/send")
def send(message_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("write")
    m = _get(c, message_id)
    if m.status == "sent":
        raise HTTPException(409, "already sent")
    try:
        service.deliver(c.db, m, c.user_id)
    except service.NotApproved as e:
        raise HTTPException(409, str(e))
    return service.message_out(m, c.db)


@router.delete("/outbox/{message_id}")
def discard(message_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("write")
    m = _get(c, message_id)
    if m.status == "sent":
        raise HTTPException(409, "sent messages are kept for the record")
    m.status = "discarded"
    audit.record(c.db, c.firm_id, c.user_id, "outbox.discarded", "outbox_message", m.id)
    return {"ok": True}


@router.post("/devices", status_code=201)
def register_device(body: DeviceIn, c: Ctx = Depends(ctx)):
    if body.platform not in ("ios", "android", "web"):
        raise HTTPException(422, "platform must be ios, android or web")
    if not EXPO_RE.match(body.expo_push_token):
        raise HTTPException(422, "not an Expo push token")
    d = c.db.scalar(select(DeviceToken).where(DeviceToken.user_id == c.user_id, DeviceToken.token == body.expo_push_token))
    if d is None:
        d = DeviceToken(firm_id=c.firm_id, user_id=c.user_id, token=body.expo_push_token, platform=body.platform)
        c.db.add(d)
        c.db.flush()
        audit.record(c.db, c.firm_id, c.user_id, "device.registered", "device", d.id, after={"platform": body.platform})
    else:
        d.last_seen_at, d.platform = utcnow(), body.platform
    return {"id": str(d.id), "platform": d.platform}


@router.get("/devices")
def list_devices(c: Ctx = Depends(ctx)):
    return [{"id": str(d.id), "platform": d.platform, "created_at": d.created_at.isoformat()}
            for d in c.db.scalars(select(DeviceToken).where(DeviceToken.user_id == c.user_id))]


@router.delete("/devices/{device_id}")
def remove_device(device_id: uuid.UUID, c: Ctx = Depends(ctx)):
    d = c.db.get(DeviceToken, device_id)
    if not d or d.user_id != c.user_id:
        raise HTTPException(404, "device not found")
    c.db.delete(d)
    audit.record(c.db, c.firm_id, c.user_id, "device.removed", "device", device_id)
    return {"ok": True}
