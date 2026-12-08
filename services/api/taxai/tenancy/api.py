"""Firm workspace: clients, entities, engagements, members, settings (F-002)."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from taxai import audit
from taxai.checklist.templates import ALIASES as ENGAGEMENT_TYPES
from taxai.deps import Ctx, ctx
from taxai.models import Client, ClientDataConsent, Engagement, Entity, FeatureFlag, Firm, Membership, User, utcnow
from taxai.tenancy.service import (CONSENT_STATEMENT, CONSENT_VERSION, active_consent, consent_required, get_client,
                                   get_engagement, tax_law_for)

router = APIRouter(tags=["workspace"])


class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    pan: str | None = Field(default=None, pattern=r"^[A-Z]{5}[0-9]{4}[A-Z]$")
    client_type: str = "individual"


class EntityIn(BaseModel):
    name: str
    kind: str = "primary"
    parent_id: uuid.UUID | None = None
    pan: str | None = None
    gstin: str | None = Field(default=None, pattern=r"^[0-9]{2}[A-Z0-9]{13}$")
    tan: str | None = None


class EngagementIn(BaseModel):
    client_id: uuid.UUID
    name: str
    financial_year: str
    engagement_type: str = "income_tax"
    prior_engagement_id: uuid.UUID | None = None

    @field_validator("engagement_type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        # An unknown type would silently get an empty checklist and no templates.
        v = v.strip().lower()
        if v not in ENGAGEMENT_TYPES:
            raise ValueError(f"unknown engagement type '{v}'; use one of {sorted(ENGAGEMENT_TYPES)}")
        return v


class SettingsIn(BaseModel):
    four_eyes: bool | None = None
    ai_enabled: bool | None = None
    require_mfa: bool | None = None
    retention_days: int | None = Field(default=None, ge=30, le=3650)
    require_client_consent: bool | None = None


class ConsentIn(BaseModel):
    accept: bool
    statement_version: str | None = None


def client_out(cl: Client) -> dict:
    return {"id": str(cl.id), "name": cl.name, "pan": cl.pan, "client_type": cl.client_type}


def engagement_out(e: Engagement) -> dict:
    return {"id": str(e.id), "client_id": str(e.client_id), "name": e.name, "financial_year": e.financial_year,
            "engagement_type": e.engagement_type, "jurisdiction": e.jurisdiction, "tax_law": e.tax_law,
            "status": e.status, "prior_engagement_id": str(e.prior_engagement_id) if e.prior_engagement_id else None,
            "created_at": e.created_at.isoformat()}


@router.get("/clients")
def list_clients(c: Ctx = Depends(ctx)):
    q = select(Client).order_by(Client.name)
    if c.role == "client":
        q = q.where(Client.id == c.client_id)
    return [client_out(x) for x in c.db.scalars(q)]


@router.post("/clients", status_code=201)
def create_client(body: ClientIn, c: Ctx = Depends(ctx)):
    c.require("write")
    cl = Client(firm_id=c.firm_id, **body.model_dump())
    c.db.add(cl)
    c.db.flush()
    c.db.add(Entity(firm_id=c.firm_id, client_id=cl.id, name=cl.name, kind="primary", pan=cl.pan))
    audit.record(c.db, c.firm_id, c.user_id, "client.created", "client", cl.id, after=body.model_dump())
    return client_out(cl)


@router.get("/clients/{client_id}/entities")
def list_entities(client_id: uuid.UUID, c: Ctx = Depends(ctx)):
    get_client(c, client_id)
    return [{"id": str(e.id), "name": e.name, "kind": e.kind, "parent_id": str(e.parent_id) if e.parent_id else None,
             "pan": e.pan, "gstin": e.gstin, "tan": e.tan}
            for e in c.db.scalars(select(Entity).where(Entity.client_id == client_id))]


@router.post("/clients/{client_id}/entities", status_code=201)
def create_entity(client_id: uuid.UUID, body: EntityIn, c: Ctx = Depends(ctx)):
    c.require("write")
    get_client(c, client_id)
    e = Entity(firm_id=c.firm_id, client_id=client_id, **body.model_dump())
    c.db.add(e)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "entity.created", "entity", e.id, after=body.model_dump())
    return {"id": str(e.id)}


def consent_out(c: Ctx, client_id: uuid.UUID) -> dict:
    cur = active_consent(c.db, client_id)
    return {"client_id": str(client_id), "required": consent_required(c.db, c.firm_id), "accepted": cur is not None,
            "statement": CONSENT_STATEMENT, "statement_version": CONSENT_VERSION,
            "accepted_by": str(cur.accepted_by) if cur and cur.accepted_by else None,
            "accepted_at": cur.accepted_at.isoformat() if cur else None,
            "accepted_version": cur.statement_version if cur else None}


@router.get("/clients/{client_id}/data-consent")
def read_consent(client_id: uuid.UUID, c: Ctx = Depends(ctx)):
    get_client(c, client_id)
    return consent_out(c, client_id)


@router.post("/clients/{client_id}/data-consent")
def record_consent(client_id: uuid.UUID, body: ConsentIn, c: Ctx = Depends(ctx)):
    c.require("write")
    get_client(c, client_id)
    cur = active_consent(c.db, client_id)
    if body.accept:
        if body.statement_version != CONSENT_VERSION:
            raise HTTPException(422, f"statement_version must be '{CONSENT_VERSION}' (read the current statement first)")
        if cur is None:
            row = ClientDataConsent(firm_id=c.firm_id, client_id=client_id, statement_version=CONSENT_VERSION,
                                    accepted_by=c.user_id)
            c.db.add(row)
            c.db.flush()
            audit.record(c.db, c.firm_id, c.user_id, "client.data_consent_given", "client", client_id,
                         after={"statement_version": CONSENT_VERSION})
    elif cur is not None:
        cur.withdrawn_at = utcnow()
        audit.record(c.db, c.firm_id, c.user_id, "client.data_consent_withdrawn", "client", client_id)
    c.db.flush()
    return consent_out(c, client_id)


@router.get("/engagements")
def list_engagements(client_id: uuid.UUID | None = None, c: Ctx = Depends(ctx)):
    q = select(Engagement).order_by(Engagement.created_at.desc())
    if c.role == "client":
        q = q.where(Engagement.client_id == c.client_id)
    if client_id:
        q = q.where(Engagement.client_id == client_id)
    return [engagement_out(e) for e in c.db.scalars(q)]


@router.post("/engagements", status_code=201)
def create_engagement(body: EngagementIn, c: Ctx = Depends(ctx)):
    c.require("write")
    get_client(c, body.client_id)
    if body.prior_engagement_id:
        get_engagement(c, body.prior_engagement_id)
    e = Engagement(firm_id=c.firm_id, tax_law=tax_law_for(body.financial_year), created_by=c.user_id,
                   **body.model_dump())
    c.db.add(e)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "engagement.created", "engagement", e.id, after=body.model_dump())
    from taxai.hooks import fire
    fire("engagement_created", c.db, e)
    return engagement_out(e)


@router.get("/engagements/{engagement_id}")
def read_engagement(engagement_id: uuid.UUID, c: Ctx = Depends(ctx)):
    return engagement_out(get_engagement(c, engagement_id))


@router.get("/firm/members")
def members(c: Ctx = Depends(ctx)):
    c.require("read")
    rows = c.db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                        .where(Membership.firm_id == c.firm_id)).all()
    return [{"user_id": str(u.id), "name": u.name, "email": u.email, "role": m.role,
             "client_id": str(m.client_id) if m.client_id else None} for m, u in rows]


@router.patch("/firm/settings")
def update_settings(body: SettingsIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    f = c.db.get(Firm, c.firm_id)
    before = dict(f.settings)
    f.settings = {**f.settings, **body.model_dump(exclude_none=True)}
    audit.record(c.db, c.firm_id, c.user_id, "firm.settings_changed", "firm", f.id, before=before, after=f.settings)
    return f.settings


@router.get("/firm/flags")
def flags(c: Ctx = Depends(ctx)):
    return {f.key: f.enabled for f in c.db.scalars(select(FeatureFlag))}


@router.put("/firm/flags/{key}")
def set_flag(key: str, enabled: bool, c: Ctx = Depends(ctx)):
    c.require("admin")
    f = c.db.scalar(select(FeatureFlag).where(FeatureFlag.key == key))
    if f is None:
        f = FeatureFlag(firm_id=c.firm_id, key=key)
        c.db.add(f)
    f.enabled = enabled
    audit.record(c.db, c.firm_id, c.user_id, "flag.set", "feature_flag", key, after={"enabled": enabled})
    return {key: enabled}


@router.get("/audit")
def audit_log(entity_type: str | None = None, entity_id: str | None = None, limit: int = 200, c: Ctx = Depends(ctx)):
    c.require("review")
    from taxai.models import AuditEvent
    q = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(min(limit, 1000))
    if entity_type:
        q = q.where(AuditEvent.entity_type == entity_type)
    if entity_id:
        q = q.where(AuditEvent.entity_id == entity_id)
    return [{"id": a.id, "actor_id": str(a.actor_id) if a.actor_id else None, "action": a.action,
             "entity_type": a.entity_type, "entity_id": a.entity_id, "before": a.before, "after": a.after,
             "meta": a.meta, "at": a.at.isoformat()} for a in c.db.scalars(q)]
