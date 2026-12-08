"""Retention and deletion (F-050).

`purge_documents` removes documents, every row derived from them (pages, fields, transactions, any
feature table with a `document_id` column, reconciliation runs that used their transactions, workpapers
built from them) and the encrypted blobs, and records audit events (ids and hashes only, no names).
Runs under the firm's RLS context, so it can never touch another tenant.
"""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import Table, delete, or_, select, text
from sqlalchemy.orm import Session

from taxai import audit
from taxai.models import (
    Base, ChecklistItem, Client, Document, Engagement, Firm, Match, Membership, ReconException, ReconRun, Transaction,
    UploadSession, Workpaper,
)
from taxai.storage import store, upload_chunk_key

DEFAULT_RETENTION_DAYS = 2920  # 8 years; Indian tax record-keeping norms. Needs legal/SME confirmation.
_CORE_HANDLED = {"documents", "checklist_items", "transactions"}
STALE_UPLOAD_DAYS = 7  # unfinished resumable uploads: chunks are dropped after this


def retention_days(db: Session, firm_id: uuid.UUID) -> int:
    f = db.get(Firm, firm_id)
    return int((f.settings or {}).get("retention_days") or DEFAULT_RETENTION_DAYS)


def _tables_with(col: str, skip: set[str]) -> list[Table]:
    from taxai.registry import import_all
    import_all()
    return [t for t in reversed(Base.metadata.sorted_tables) if col in t.c and t.name not in skip]


def _delete_blob(key: str | None) -> None:
    if key:
        try:
            store().delete(key)
        except (OSError, ValueError):
            pass  # missing blob is fine: the goal state (no blob) holds


def purge_documents(db: Session, firm_id: uuid.UUID, doc_ids: list[uuid.UUID], actor_id: uuid.UUID | None,
                    reason: str) -> dict:
    if not doc_ids:
        return {"documents": 0, "transactions": 0, "recon_runs": 0, "workpapers": 0, "blobs": 0}
    docs = list(db.scalars(select(Document).where(Document.id.in_(doc_ids))))
    ids = [d.id for d in docs]
    sids = [str(i) for i in ids]
    txn_ids = [t for (t,) in db.execute(select(Transaction.id).where(Transaction.document_id.in_(ids)))]
    # Reconciliation runs that consumed these transactions are no longer reproducible: remove them.
    run_ids = set()
    if txn_ids:
        run_ids |= {r for (r,) in db.execute(select(Match.run_id).where(or_(Match.left_txn_id.in_(txn_ids),
                                                                              Match.right_txn_id.in_(txn_ids))))}
        run_ids |= {r for (r,) in db.execute(select(ReconException.run_id).where(
            or_(ReconException.left_txn_id.in_(txn_ids), ReconException.right_txn_id.in_(txn_ids))))}
    # Workpapers whose frozen manifest references a purged document.
    wps = [w for w in db.scalars(select(Workpaper).where(Workpaper.engagement_id.in_({d.engagement_id for d in docs})))
           if any(s in str(w.manifest or {}) for s in sids)]
    blobs = 0
    for w in wps:
        for k in (w.xlsx_key, w.binder_key):
            _delete_blob(k)
            blobs += bool(k)
        db.delete(w)
    if run_ids:
        db.execute(delete(ReconRun).where(ReconRun.id.in_(run_ids)))
    for t in _tables_with("document_id", _CORE_HANDLED):  # pages, fields, comments, portal uploads, feature tables
        db.execute(t.delete().where(t.c.document_id.in_(ids)))
    db.execute(delete(Transaction).where(Transaction.document_id.in_(ids)))
    for it in db.scalars(select(ChecklistItem).where(ChecklistItem.document_id.in_(ids))):
        it.status, it.document_id = "missing", None
    for d in docs:
        _delete_blob(d.storage_key)
        blobs += 1
        audit.record(db, firm_id, actor_id, "retention.document_deleted", "document", d.id,
                     before={"sha256": d.sha256, "engagement_id": d.engagement_id, "created_at": d.created_at}, reason=reason)
        db.delete(d)
    db.flush()
    out = {"documents": len(docs), "transactions": len(txn_ids), "recon_runs": len(run_ids), "workpapers": len(wps),
           "blobs": blobs}
    audit.record(db, firm_id, actor_id, "retention.purged", "firm", firm_id, after=out, reason=reason)
    return out


def sweep(db: Session, firm_id: uuid.UUID, now: datetime | None = None) -> dict:
    days = retention_days(db, firm_id)
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    ids = [i for (i,) in db.execute(select(Document.id).where(Document.created_at < cutoff))]
    out = purge_documents(db, firm_id, ids, None, f"retention policy: older than {days} days")
    return {**out, "retention_days": days, "cutoff": cutoff.isoformat(),
            "stale_uploads_aborted": abort_stale_uploads(db, now)}


def abort_stale_uploads(db: Session, now: datetime | None = None) -> int:
    """Resumable uploads never completed: drop their encrypted chunks (the session row stays as a record)."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=STALE_UPLOAD_DAYS)
    stale = db.scalars(select(UploadSession).where(UploadSession.status == "open", UploadSession.created_at < cutoff)).all()
    for u in stale:
        for n in range(u.chunks):
            _delete_blob(upload_chunk_key(u.firm_id, u.id, n))
        u.status = "aborted"
    return len(stale)


def erase_client(db: Session, firm_id: uuid.UUID, client_id: uuid.UUID, actor_id: uuid.UUID,
                 reason: str = "right to delete") -> dict:
    """Right to delete: every document, derived row, engagement record and portal account for one client."""
    cl = db.get(Client, client_id)
    eng_ids = [e for (e,) in db.execute(select(Engagement.id).where(Engagement.client_id == client_id))]
    doc_ids = [d for (d,) in db.execute(select(Document.id).where(Document.engagement_id.in_(eng_ids)))] if eng_ids else []
    out = purge_documents(db, firm_id, doc_ids, actor_id, f"right to delete: {reason}")
    if eng_ids:
        for w in db.scalars(select(Workpaper).where(Workpaper.engagement_id.in_(eng_ids))):
            _delete_blob(w.xlsx_key)
            _delete_blob(w.binder_key)
        for t in _tables_with("engagement_id", {"engagements"}):  # tasks, comments, outbox, portal, recon, ...
            db.execute(t.delete().where(t.c.engagement_id.in_(eng_ids)))
        db.execute(text("delete from share_links where scope->>'engagement_id' = any(:ids)"),
                   {"ids": [str(e) for e in eng_ids]})
    client_users = [m.user_id for m in db.scalars(select(Membership).where(Membership.client_id == client_id))]
    db.execute(delete(Membership).where(Membership.client_id == client_id))
    db.execute(delete(Engagement).where(Engagement.client_id == client_id))
    db.delete(cl)
    db.flush()
    out = {**out, "engagements": len(eng_ids), "client_accounts_removed": len(client_users)}
    audit.record(db, firm_id, actor_id, "privacy.client_erased", "client", client_id, after=out, reason=reason)
    return out
