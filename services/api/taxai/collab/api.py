"""Tasks (F-041), comments / mentions (F-042) and notifications."""
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from taxai import audit
from taxai.collab import refs, service
from taxai.collab.models import Notification
from taxai.deps import Ctx, ctx
from taxai.models import Comment, Document, Membership, ReconException, Task, User, utcnow
from taxai.tenancy.service import get_engagement

router = APIRouter(tags=["collaboration"])


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    ref_type: str | None = None
    ref_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    due_date: date | None = None
    sla_days: int | None = Field(default=None, ge=0, le=365)


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    assignee_id: uuid.UUID | None = None
    due_date: date | None = None
    status: str | None = None


class CommentIn(BaseModel):
    ref_type: str
    ref_id: uuid.UUID
    ref_version: str | None = Field(default=None, max_length=40)
    document_id: uuid.UUID | None = None
    page_no: int | None = Field(default=None, ge=1)
    body: str = Field(min_length=1, max_length=10000)
    mentions: list[str] = []  # user ids or emails of staff members


def _check_ref(c: Ctx, engagement_id: uuid.UUID, ref_type: str | None, ref_id: uuid.UUID | None):
    if ref_type is None and ref_id is None:
        return
    if not (ref_type and ref_id):
        raise HTTPException(422, "ref_type and ref_id go together")
    r = refs.resolve(c.db, ref_type, ref_id)
    if r.engagement_id != engagement_id:
        raise HTTPException(422, "referenced item belongs to another engagement")


# ---------------------------------------------------------------- tasks

@router.post("/engagements/{engagement_id}/tasks", status_code=201)
def create_task(engagement_id: uuid.UUID, body: TaskIn, c: Ctx = Depends(ctx)):
    c.require("write")
    e = get_engagement(c, engagement_id)
    _check_ref(c, e.id, body.ref_type, body.ref_id)
    t = service.create_task(c.db, c.firm_id, c.user_id, engagement_id=e.id, title=body.title, ref_type=body.ref_type,
                            ref_id=body.ref_id, assignee_id=body.assignee_id, due_date=body.due_date, sla=body.sla_days)
    return service.task_out(t)


def _filtered(c: Ctx, *, engagement_id=None, mine=False, overdue=False, status=None, assignee_id=None, ref_type=None,
              due_before=None) -> list[dict]:
    q = select(Task).order_by(Task.due_date.asc().nulls_last(), Task.created_at)
    if engagement_id:
        q = q.where(Task.engagement_id == engagement_id)
    if mine:
        q = q.where(Task.assignee_id == c.user_id)
    if assignee_id:
        q = q.where(Task.assignee_id == assignee_id)
    if ref_type:
        q = q.where(Task.ref_type == ref_type)
    if status == "all":
        pass
    elif status:
        if status not in service.TASK_STATUSES:
            raise HTTPException(422, "unknown status")
        q = q.where(Task.status == status)
    else:
        q = q.where(Task.status.in_(service.OPEN_STATUSES))
    if overdue:
        q = q.where(Task.status.in_(service.OPEN_STATUSES), Task.due_date < service.today())
    if due_before:
        q = q.where(Task.due_date <= due_before)
    return [service.task_out(t) for t in c.db.scalars(q)]


@router.get("/engagements/{engagement_id}/tasks")
def engagement_tasks(engagement_id: uuid.UUID, mine: bool = False, overdue: bool = False, status: str | None = None,
                     assignee_id: uuid.UUID | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    get_engagement(c, engagement_id)
    return _filtered(c, engagement_id=engagement_id, mine=mine, overdue=overdue, status=status, assignee_id=assignee_id)


@router.get("/tasks")
def list_tasks(mine: bool = False, overdue: bool = False, status: str | None = None, engagement_id: uuid.UUID | None = None,
               assignee_id: uuid.UUID | None = None, ref_type: str | None = None, due_before: date | None = None,
               c: Ctx = Depends(ctx)):
    c.require("read")
    return _filtered(c, engagement_id=engagement_id, mine=mine, overdue=overdue, status=status,
                     assignee_id=assignee_id, ref_type=ref_type, due_before=due_before)


@router.get("/tasks/overdue")
def overdue_summary(mine: bool = False, c: Ctx = Depends(ctx)):
    """Everything past its due date: tasks and assigned reconciliation exceptions (SLA dashboard)."""
    c.require("read")
    tasks = _filtered(c, mine=mine, overdue=True)
    q = select(ReconException).where(ReconException.status == "open", ReconException.due_date < service.today())
    if mine:
        q = q.where(ReconException.assignee_id == c.user_id)
    exc = [{"id": str(x.id), "engagement_id": str(x.engagement_id), "kind": x.kind, "severity": x.severity,
            "amount_paise": x.amount_paise, "assignee_id": str(x.assignee_id) if x.assignee_id else None,
            "due_date": x.due_date.isoformat(), "days_overdue": (service.today() - x.due_date).days}
           for x in c.db.scalars(q.order_by(ReconException.due_date))]
    return {"tasks": tasks, "exceptions": exc, "counts": {"tasks": len(tasks), "exceptions": len(exc)}}


def _task(c: Ctx, task_id: uuid.UUID) -> Task:
    t = c.db.get(Task, task_id)
    if not t:
        raise HTTPException(404, "task not found")
    get_engagement(c, t.engagement_id)
    return t


@router.get("/tasks/{task_id}")
def read_task(task_id: uuid.UUID, c: Ctx = Depends(ctx)):
    c.require("read")
    return service.task_out(_task(c, task_id))


@router.patch("/tasks/{task_id}")
def patch_task(task_id: uuid.UUID, body: TaskPatch, c: Ctx = Depends(ctx)):
    c.require("write")
    t = _task(c, task_id)
    before = service.task_out(t)
    fields = body.model_fields_set
    if "status" in fields:
        if body.status not in service.TASK_STATUSES:
            raise HTTPException(422, f"status must be one of {', '.join(service.TASK_STATUSES)}")
        t.status = body.status
    if "title" in fields and body.title:
        t.title = body.title
    if "due_date" in fields:
        t.due_date = body.due_date
    reassigned = "assignee_id" in fields and body.assignee_id != t.assignee_id
    if reassigned:
        if body.assignee_id:
            service.staff_member(c.db, c.firm_id, body.assignee_id)
        t.assignee_id = body.assignee_id
    audit.record(c.db, c.firm_id, c.user_id, "task.updated", "task", t.id, before=before, after=service.task_out(t))
    if reassigned and t.assignee_id and t.assignee_id != c.user_id:
        actor = c.db.get(User, c.user_id)
        service.notify(c.db, c.firm_id, t.assignee_id, "assignment", f"{actor.name} assigned you: {t.title}",
                       engagement_id=t.engagement_id, ref_type="task", ref_id=t.id, actor_id=c.user_id)
    return service.task_out(t)


# ---------------------------------------------------------------- comments / mentions

def comment_out(cm: Comment, current_version: str | None = None) -> dict:
    return {"id": str(cm.id), "engagement_id": str(cm.engagement_id), "ref_type": cm.ref_type, "ref_id": str(cm.ref_id),
            "ref_version": cm.ref_version, "document_id": str(cm.document_id) if cm.document_id else None,
            "page_no": cm.page_no, "body": cm.body, "mentions": cm.mentions or [], "author_id": str(cm.author_id),
            "created_at": cm.created_at.isoformat(), "current_version": current_version,
            "stale": bool(current_version and cm.ref_version and current_version != cm.ref_version)}


def _resolve_mentions(c: Ctx, mentions: list[str]) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for m in mentions:
        uid = None
        try:
            uid = uuid.UUID(m)
        except ValueError:
            u = c.db.scalar(select(User).join(Membership, Membership.user_id == User.id)
                            .where(User.email == m.lower().lstrip("@"), Membership.firm_id == c.firm_id))
            uid = u.id if u else None
        if uid is None:
            raise HTTPException(422, f"unknown mention '{m}'")
        service.staff_member(c.db, c.firm_id, uid)
        if uid not in out:
            out.append(uid)
    return out


@router.post("/comments", status_code=201)
def create_comment(body: CommentIn, c: Ctx = Depends(ctx)):
    c.require("write")
    r = refs.resolve(c.db, body.ref_type, body.ref_id)
    get_engagement(c, r.engagement_id)
    document_id, page_no, page_count = r.document_id, r.page_no, r.page_count
    if body.document_id:
        d = c.db.get(Document, body.document_id)
        if not d or d.engagement_id != r.engagement_id:
            raise HTTPException(422, "document does not belong to the referenced engagement")
        if document_id and document_id != d.id:
            raise HTTPException(422, "document_id does not match the referenced item")
        document_id, page_count = d.id, d.page_count
    if body.page_no is not None:
        if document_id is None:
            raise HTTPException(422, "page_no needs a document")
        if page_count and body.page_no > page_count:
            raise HTTPException(422, f"page {body.page_no} out of range (document has {page_count} pages)")
        page_no = body.page_no
    mentioned = _resolve_mentions(c, body.mentions)
    cm = Comment(firm_id=c.firm_id, engagement_id=r.engagement_id, ref_type=body.ref_type, ref_id=body.ref_id,
                 ref_version=body.ref_version or r.version, document_id=document_id, page_no=page_no, body=body.body,
                 mentions=[str(u) for u in mentioned], author_id=c.user_id)
    c.db.add(cm)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "comment.created", "comment", cm.id,
                 after={"ref_type": cm.ref_type, "ref_id": cm.ref_id, "ref_version": cm.ref_version,
                        "document_id": document_id, "page_no": page_no, "mentions": cm.mentions})
    author = c.db.get(User, c.user_id)
    for uid in mentioned:
        if uid == c.user_id:
            continue
        t = service.create_task(c.db, c.firm_id, c.user_id, engagement_id=r.engagement_id,
                                title=f"Mentioned by {author.name}: {body.body[:120]}", ref_type="comment", ref_id=cm.id)
        t.assignee_id = uid  # assigned silently here; the mention notification below covers it
        service.notify(c.db, c.firm_id, uid, "mention", f"{author.name} mentioned you", body=body.body[:300],
                       engagement_id=r.engagement_id, ref_type="comment", ref_id=cm.id, actor_id=c.user_id)
    return comment_out(cm, r.version)


@router.get("/comments")
def list_comments(ref_type: str | None = None, ref_id: uuid.UUID | None = None, engagement_id: uuid.UUID | None = None,
                  document_id: uuid.UUID | None = None, page_no: int | None = None, c: Ctx = Depends(ctx)):
    c.require("read")
    if not (ref_id or engagement_id or document_id):
        raise HTTPException(422, "filter by ref_type+ref_id, engagement_id or document_id")
    q = select(Comment).order_by(Comment.created_at)
    current = None
    if ref_id:
        if not ref_type:
            raise HTTPException(422, "ref_type is required with ref_id")
        r = refs.resolve(c.db, ref_type, ref_id)
        get_engagement(c, r.engagement_id)
        current = r.version
        q = q.where(Comment.ref_type == ref_type, Comment.ref_id == ref_id)
    if engagement_id:
        get_engagement(c, engagement_id)
        q = q.where(Comment.engagement_id == engagement_id)
    if document_id:
        d = c.db.get(Document, document_id)
        if not d:
            raise HTTPException(404, "document not found")
        get_engagement(c, d.engagement_id)
        q = q.where(or_(Comment.document_id == document_id,
                        (Comment.ref_type == "document") & (Comment.ref_id == document_id)))
        current = current or f"sha256:{d.sha256[:16]}"
    if page_no is not None:
        q = q.where(Comment.page_no == page_no)
    return [comment_out(cm, current if (ref_id or cm.ref_type == "document") else None) for cm in c.db.scalars(q)]


# ---------------------------------------------------------------- notifications

@router.get("/notifications")
def list_notifications(unread: bool = False, c: Ctx = Depends(ctx)):
    q = select(Notification).where(Notification.user_id == c.user_id).order_by(Notification.created_at.desc()).limit(200)
    if unread:
        q = q.where(Notification.read_at.is_(None))
    return [{"id": str(n.id), "kind": n.kind, "title": n.title, "body": n.body,
             "engagement_id": str(n.engagement_id) if n.engagement_id else None, "ref_type": n.ref_type,
             "ref_id": str(n.ref_id) if n.ref_id else None, "read": n.read_at is not None,
             "created_at": n.created_at.isoformat()} for n in c.db.scalars(q)]


@router.post("/notifications/{notification_id}/read")
def mark_read(notification_id: uuid.UUID, c: Ctx = Depends(ctx)):
    n = c.db.get(Notification, notification_id)
    if not n or n.user_id != c.user_id:
        raise HTTPException(404, "notification not found")
    n.read_at = n.read_at or utcnow()
    return {"ok": True}
