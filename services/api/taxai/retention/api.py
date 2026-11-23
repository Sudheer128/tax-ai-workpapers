"""Retention policy and right-to-delete (F-050). Admin only."""
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from taxai.deps import Ctx, ctx
from taxai.models import Client
from taxai.retention import service

router = APIRouter(tags=["retention"])


class EraseIn(BaseModel):
    confirm_client_name: str = Field(min_length=1)  # typed confirmation, must match the client's name
    reason: str = Field(min_length=3, max_length=500)


@router.get("/retention/policy")
def policy(c: Ctx = Depends(ctx)):
    c.require("admin")
    return {"retention_days": service.retention_days(c.db, c.firm_id), "default_days": service.DEFAULT_RETENTION_DAYS,
            "applies_to": "documents, extracted data, transactions, reconciliations and workpapers built from them, stored files",
            "change_via": "PATCH /v1/firm/settings {retention_days}"}


@router.post("/retention/run")
def run_now(c: Ctx = Depends(ctx)):
    c.require("admin")
    return service.sweep(c.db, c.firm_id)


@router.post("/privacy/clients/{client_id}/erase")
def erase(client_id: uuid.UUID, body: EraseIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    cl = c.db.get(Client, client_id)
    if not cl:
        raise HTTPException(404, "client not found")
    if body.confirm_client_name.strip() != cl.name:
        raise HTTPException(422, "confirmation does not match the client's name")
    return service.erase_client(c.db, c.firm_id, client_id, c.user_id, body.reason)
