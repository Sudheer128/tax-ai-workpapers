"""Append-only audit trail (F-040): actor, time, action, prior value, source."""
import uuid

from sqlalchemy.orm import Session

from taxai.models import AuditEvent


def record(db: Session, firm_id: uuid.UUID, actor_id: uuid.UUID | None, action: str, entity_type: str,
           entity_id=None, before: dict | None = None, after: dict | None = None, **meta) -> None:
    db.add(AuditEvent(
        firm_id=firm_id, actor_id=actor_id, action=action, entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        before=_jsonable(before), after=_jsonable(after), meta=_jsonable(meta) or {},
    ))


def _jsonable(d):
    if d is None:
        return None
    out = {}
    for k, v in d.items():
        out[k] = v if isinstance(v, (str, int, float, bool, type(None), list, dict)) else str(v)
    return out
