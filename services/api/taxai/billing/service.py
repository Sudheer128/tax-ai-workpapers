"""Usage metering and credit balance (F-055).

Every billable unit is a `UsageEvent` row; billing totals are computed only from those rows, so the
usage page, the remaining balance and any invoice reconcile by construction. Metering is idempotent:
reprocessing a document replaces its usage rows instead of adding more.
"""
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.billing import plans
from taxai.billing.models import BillingAccount, CreditGrant, Payment
from taxai.models import Document, Firm, UsageEvent, Workpaper, utcnow

BILLABLE_DOC_STATUSES = ("ready", "needs_review")


def account(db: Session, firm_id: uuid.UUID) -> BillingAccount:
    a = db.scalar(select(BillingAccount).where(BillingAccount.firm_id == firm_id))
    if a is None:
        a = BillingAccount(firm_id=firm_id, plan_code=plans.DEFAULT_PLAN)
        db.add(a)
        db.flush()
    return a


def period(now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or datetime.now(timezone.utc)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
    return start, end


def meter(db: Session, firm_id: uuid.UUID, kind: str, quantity: int, ref: dict, cost_micros: int = 0) -> UsageEvent:
    ev = UsageEvent(firm_id=firm_id, kind=kind, quantity=quantity, cost_micros=cost_micros,
                    credits=plans.CREDIT_RATES.get(kind, 0) * quantity, ref=ref)
    db.add(ev)
    return ev


def meter_document(db: Session, doc: Document) -> None:
    db.execute(delete(UsageEvent).where(UsageEvent.kind.in_(("document_processed", "page_processed")),
                                        UsageEvent.ref["document_id"].astext == str(doc.id)))
    if doc.status not in BILLABLE_DOC_STATUSES:
        return  # rejected / failed / duplicate documents are never charged
    ref = {"document_id": str(doc.id), "engagement_id": str(doc.engagement_id)}
    meter(db, doc.firm_id, "document_processed", 1, ref)
    meter(db, doc.firm_id, "page_processed", max(doc.page_count or 1, 1), ref)


def meter_workpaper(db: Session, wp: Workpaper) -> None:
    key = f"{wp.id}:v{wp.version}"
    exists = db.scalar(select(func.count()).select_from(UsageEvent).where(
        UsageEvent.kind == "workpaper_export", UsageEvent.ref["workpaper_key"].astext == key))
    if not exists:
        meter(db, wp.firm_id, "workpaper_export", 1,
              {"workpaper_key": key, "workpaper_id": str(wp.id), "engagement_id": str(wp.engagement_id)})


def usage(db: Session, firm_id: uuid.UUID, start: datetime, end: datetime) -> dict:
    rows = db.execute(select(UsageEvent.kind, func.count(), func.coalesce(func.sum(UsageEvent.quantity), 0),
                             func.coalesce(func.sum(UsageEvent.credits), 0), func.coalesce(func.sum(UsageEvent.cost_micros), 0))
                      .where(UsageEvent.firm_id == firm_id, UsageEvent.at >= start, UsageEvent.at < end)
                      .group_by(UsageEvent.kind)).all()
    by_kind = {k: {"events": int(n), "quantity": int(q), "credits": int(cr), "cost_micros": int(cm),
                   "credit_rate": plans.CREDIT_RATES.get(k, 0)} for k, n, q, cr, cm in rows}
    return {"period_start": start.isoformat(), "period_end": end.isoformat(), "by_kind": by_kind,
            "total_credits": sum(v["credits"] for v in by_kind.values()),
            "total_cost_micros": sum(v["cost_micros"] for v in by_kind.values()),
            "total_events": sum(v["events"] for v in by_kind.values())}


def grants(db: Session, firm_id: uuid.UUID, start: datetime, end: datetime) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(CreditGrant.credits), 0)).where(
        CreditGrant.firm_id == firm_id, CreditGrant.at >= start, CreditGrant.at < end)) or 0)


def balance(db: Session, firm_id: uuid.UUID) -> dict:
    a = account(db, firm_id)
    start, end = period()
    plan = plans.PLANS[a.plan_code]
    used = usage(db, firm_id, start, end)["total_credits"]
    extra = grants(db, firm_id, start, end)
    allowance = plan["monthly_credits"] + extra
    return {"plan_code": a.plan_code, "plan": plan, "period_start": start.isoformat(), "period_end": end.isoformat(),
            "monthly_credits": plan["monthly_credits"], "extra_credits": extra, "allowance": allowance,
            "used_credits": used, "remaining_credits": max(allowance - used, 0),
            "credit_rates": plans.CREDIT_RATES, "min_credits_per_file": plans.MIN_CREDITS_PER_FILE,
            "files_you_can_upload": max(allowance - used, 0) // plans.MIN_CREDITS_PER_FILE}


def check_upload(db: Session, firm_id: uuid.UUID, n_files: int) -> None:
    """Refuse an upload *before* any file is stored when it cannot fit in the remaining credits."""
    f = db.get(Firm, firm_id)
    if f is not None and f.is_demo:
        return  # demo workspaces only take the synthetic sample (guarded separately)
    b = balance(db, firm_id)
    need = n_files * plans.MIN_CREDITS_PER_FILE
    if b["remaining_credits"] < need:
        raise HTTPException(402, f"Plan limit reached: these {n_files} file(s) need at least {need} credits and "
                                 f"{b['remaining_credits']} remain on the {b['plan']['name']} plan until "
                                 f"{b['period_end'][:10]}. Upgrade or buy a credit pack under Billing.")


def grant(db: Session, firm_id: uuid.UUID, credits: int, source: str, source_ref: str, actor_id=None) -> CreditGrant | None:
    if db.scalar(select(CreditGrant).where(CreditGrant.firm_id == firm_id, CreditGrant.source == source,
                                          CreditGrant.source_ref == source_ref)):
        return None  # idempotent
    g = CreditGrant(firm_id=firm_id, credits=credits, source=source, source_ref=source_ref)
    db.add(g)
    db.flush()
    audit.record(db, firm_id, actor_id, "billing.credits_granted", "credit_grant", g.id,
                 after={"credits": credits, "source": source})
    return g


def fulfil(db: Session, p: Payment, payment_id: str, raw: dict | None = None) -> Payment:
    """Mark a payment paid and apply it. Idempotent (webhook and client verification may both arrive)."""
    if p.status == "paid":
        return p
    p.status, p.provider_payment_id, p.paid_at = "paid", payment_id, utcnow()
    if raw:
        p.raw = raw
    if p.item_type == "plan":
        a = account(db, p.firm_id)
        before = a.plan_code
        a.plan_code, a.plan_changed_at = p.item_code, utcnow()
        audit.record(db, p.firm_id, None, "billing.plan_changed", "billing_account", a.id,
                     before={"plan_code": before}, after={"plan_code": a.plan_code, "payment_id": payment_id})
    else:
        grant(db, p.firm_id, plans.CREDIT_PACKS[p.item_code]["credits"], "purchase", payment_id)
    audit.record(db, p.firm_id, None, "billing.payment_captured", "payment", p.id,
                 after={"amount_paise": p.amount_paise, "item": f"{p.item_type}:{p.item_code}"})
    return p
