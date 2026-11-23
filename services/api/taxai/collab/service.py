"""Tasks with SLA (F-041) and notifications for mentions / assignments."""
import uuid
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.collab.models import Notification
from taxai.models import Firm, Membership, Task, User

OPEN_STATUSES = ("open", "in_progress", "blocked")
TASK_STATUSES = OPEN_STATUSES + ("done", "cancelled")
# Default SLA in calendar days by what the task is about; firms override via settings.task_sla_days.
DEFAULT_SLA_DAYS = {"exception": 3, "field": 2, "comment": 2, "checklist_item": 5, "portal_request": 7, None: 5}


def today() -> date:
    return date.today()


def sla_days(db: Session, firm_id: uuid.UUID, ref_type: str | None) -> int:
    f = db.get(Firm, firm_id)
    custom = (f.settings or {}).get("task_sla_days", {}) if f else {}
    if isinstance(custom, dict) and str(ref_type) in custom:
        return int(custom[str(ref_type)])
    return DEFAULT_SLA_DAYS.get(ref_type, DEFAULT_SLA_DAYS[None])


def staff_member(db: Session, firm_id: uuid.UUID, user_id: uuid.UUID) -> Membership:
    m = db.scalar(select(Membership).where(Membership.firm_id == firm_id, Membership.user_id == user_id))
    if not m or m.role == "client":
        raise HTTPException(422, "assignee / mention must be a staff member of this firm")
    return m


def sla_state(t: Task, on: date | None = None) -> dict:
    on = on or today()
    if t.status not in OPEN_STATUSES:
        return {"overdue": False, "days_overdue": 0, "sla_state": t.status}
    if t.due_date is None:
        return {"overdue": False, "days_overdue": 0, "sla_state": "no_due_date"}
    d = (on - t.due_date).days
    state = "overdue" if d > 0 else ("due_today" if d == 0 else ("due_soon" if d >= -1 else "on_track"))
    return {"overdue": d > 0, "days_overdue": max(d, 0), "sla_state": state}


def task_out(t: Task) -> dict:
    return {"id": str(t.id), "engagement_id": str(t.engagement_id), "title": t.title, "ref_type": t.ref_type,
            "ref_id": str(t.ref_id) if t.ref_id else None, "assignee_id": str(t.assignee_id) if t.assignee_id else None,
            "due_date": t.due_date.isoformat() if t.due_date else None, "status": t.status,
            "created_by": str(t.created_by) if t.created_by else None, "created_at": t.created_at.isoformat(),
            **sla_state(t)}


def notify(db: Session, firm_id: uuid.UUID, user_id: uuid.UUID, kind: str, title: str, *, body: str = "",
           engagement_id: uuid.UUID | None = None, ref_type: str | None = None, ref_id: uuid.UUID | None = None,
           actor_id: uuid.UUID) -> Notification:
    n = Notification(firm_id=firm_id, user_id=user_id, kind=kind, title=title[:300], body=body[:2000],
                     engagement_id=engagement_id, ref_type=ref_type, ref_id=ref_id)
    db.add(n)
    db.flush()
    from taxai.messaging.service import notify_push
    notify_push(db, firm_id, user_id, title, body[:180] or title, triggered_by=actor_id)
    return n


def create_task(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID, *, engagement_id: uuid.UUID, title: str,
                ref_type: str | None = None, ref_id: uuid.UUID | None = None, assignee_id: uuid.UUID | None = None,
                due_date: date | None = None, sla: int | None = None) -> Task:
    if assignee_id:
        staff_member(db, firm_id, assignee_id)
    if due_date is None:
        due_date = today() + timedelta(days=sla if sla is not None else sla_days(db, firm_id, ref_type))
    t = Task(firm_id=firm_id, engagement_id=engagement_id, title=title[:300], ref_type=ref_type, ref_id=ref_id,
             assignee_id=assignee_id, due_date=due_date, status="open", created_by=actor_id)
    db.add(t)
    db.flush()
    audit.record(db, firm_id, actor_id, "task.created", "task", t.id,
                 after={"title": t.title, "assignee_id": assignee_id, "due_date": due_date, "ref_type": ref_type})
    if assignee_id and assignee_id != actor_id:
        actor = db.get(User, actor_id)
        notify(db, firm_id, assignee_id, "assignment", f"{actor.name if actor else 'Someone'} assigned you: {t.title}",
               engagement_id=engagement_id, ref_type="task", ref_id=t.id, actor_id=actor_id)
    return t
