"""Billing: plan, remaining credits, usage that reconciles with UsageEvent, Razorpay checkout + webhook (F-055)."""
import json
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.billing import plans, service
from taxai.billing.models import Payment
from taxai.billing.razorpay import Razorpay, RazorpayError
from taxai.db import set_context
from taxai.deps import Ctx, ctx, get_db
from taxai.models import UsageEvent

router = APIRouter(prefix="/billing", tags=["billing"])


class CheckoutIn(BaseModel):
    plan_code: str | None = None
    pack_code: str | None = None


class VerifyIn(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str


@router.get("/plans")
def catalog():
    return {"plans": plans.PLANS, "credit_packs": plans.CREDIT_PACKS, "credit_rates": plans.CREDIT_RATES,
            "currency": "INR", "amounts_in": "paise"}


@router.get("/plan")
def plan(c: Ctx = Depends(ctx)):
    c.require("read")
    return service.balance(c.db, c.firm_id)


@router.get("/usage")
def usage(month: str | None = None, c: Ctx = Depends(ctx)):
    """Totals by kind for a billing period (default: current month, `month=YYYY-MM`)."""
    c.require("read")
    at = None
    if month:
        if not re.match(r"^\d{4}-\d{2}$", month):
            raise HTTPException(422, "month must look like 2026-11")
        at = datetime(int(month[:4]), int(month[5:]), 1, tzinfo=timezone.utc)
    start, end = service.period(at)
    return service.usage(c.db, c.firm_id, start, end)


@router.get("/usage/events")
def usage_events(month: str | None = None, limit: int = 500, c: Ctx = Depends(ctx)):
    c.require("read")
    at = datetime(int(month[:4]), int(month[5:]), 1, tzinfo=timezone.utc) if month else None
    start, end = service.period(at)
    q = (select(UsageEvent).where(UsageEvent.at >= start, UsageEvent.at < end)
         .order_by(UsageEvent.id).limit(min(limit, 5000)))
    return [{"id": e.id, "kind": e.kind, "quantity": e.quantity, "credits": e.credits, "cost_micros": e.cost_micros,
             "ref": e.ref, "at": e.at.isoformat()} for e in c.db.scalars(q)]


@router.post("/checkout")
def checkout(body: CheckoutIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    if bool(body.plan_code) == bool(body.pack_code):
        raise HTTPException(422, "choose exactly one of plan_code or pack_code")
    if body.plan_code:
        item = plans.PLANS.get(body.plan_code)
        item_type, code = "plan", body.plan_code
    else:
        item = plans.CREDIT_PACKS.get(body.pack_code)
        item_type, code = "pack", body.pack_code
    if not item or item["price_paise"] <= 0:
        raise HTTPException(422, "unknown or free item")
    rp = Razorpay()
    receipt = f"{item_type}-{uuid.uuid4().hex[:12]}"
    try:
        order = rp.create_order(item["price_paise"], receipt, {"firm_id": str(c.firm_id), "item": f"{item_type}:{code}"})
    except RazorpayError as e:
        raise HTTPException(502, str(e))
    p = Payment(firm_id=c.firm_id, item_type=item_type, item_code=code, amount_paise=item["price_paise"],
                provider_order_id=order["id"])
    c.db.add(p)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "billing.checkout_started", "payment", p.id,
                 after={"item": f"{item_type}:{code}", "amount_paise": p.amount_paise})
    return {"payment_id": str(p.id), "order_id": order["id"], "key_id": rp.key_id, "amount_paise": p.amount_paise,
            "currency": "INR", "name": item["name"], "mode": rp.s.mode}


@router.post("/checkout/verify")
def verify(body: VerifyIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    p = c.db.scalar(select(Payment).where(Payment.provider_order_id == body.razorpay_order_id))
    if not p:
        raise HTTPException(404, "order not found")
    if not Razorpay().verify_payment(body.razorpay_order_id, body.razorpay_payment_id, body.razorpay_signature):
        audit.record(c.db, c.firm_id, c.user_id, "billing.signature_invalid", "payment", p.id)
        raise HTTPException(400, "invalid payment signature")
    service.fulfil(c.db, p, body.razorpay_payment_id)
    return {"status": p.status, **service.balance(c.db, c.firm_id)}


@router.post("/webhooks/razorpay")
async def webhook(request: Request, db: Session = Depends(get_db, scope="function")):
    raw = await request.body()
    if not Razorpay().verify_webhook(raw, request.headers.get("x-razorpay-signature")):
        raise HTTPException(400, "invalid webhook signature")
    ev = json.loads(raw)
    payload = ev.get("payload", {})
    pay = (payload.get("payment") or {}).get("entity") or {}
    order = (payload.get("order") or {}).get("entity") or {}
    order_id = order.get("id") or pay.get("order_id")
    notes = order.get("notes") or pay.get("notes") or {}
    try:
        firm_id = uuid.UUID(str(notes.get("firm_id")))
    except ValueError:
        return {"ok": True, "ignored": "no firm reference"}
    set_context(db, firm_id, None)
    p = db.scalar(select(Payment).where(Payment.provider_order_id == order_id))
    if p is None:
        return {"ok": True, "ignored": "unknown order"}
    if ev.get("event") in ("payment.captured", "order.paid"):
        amount = pay.get("amount", order.get("amount_paid"))
        if amount is not None and int(amount) != p.amount_paise:
            audit.record(db, firm_id, None, "billing.amount_mismatch", "payment", p.id, after={"amount": amount})
            return {"ok": False, "ignored": "amount mismatch"}  # recorded; not applied
        service.fulfil(db, p, pay.get("id") or f"order:{order_id}", raw=ev)
    elif ev.get("event") == "payment.failed" and p.status != "paid":
        p.status = "failed"
        audit.record(db, firm_id, None, "billing.payment_failed", "payment", p.id)
    return {"ok": True, "status": p.status}
