"""Database access with tenant context.

Every tenant-scoped table has a row-level security policy keyed on the
`app.firm_id` setting. `tenant_session` sets it per transaction (SET LOCAL),
so a query can never see another firm's rows even if application code forgets
a filter (F-049).
"""
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from taxai.config import get_settings

_engine = None
_SessionLocal = None


def engine():
    global _engine, _SessionLocal
    if _engine is None:
        _engine = create_engine(get_settings().database_url, pool_pre_ping=True, future=True)
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def reset_engine():
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def set_context(db: Session, firm_id: uuid.UUID | None, user_id: uuid.UUID | None = None) -> None:
    db.execute(text("select set_config('app.firm_id', :f, true)"), {"f": str(firm_id) if firm_id else ""})
    db.execute(text("select set_config('app.user_id', :u, true)"), {"u": str(user_id) if user_id else ""})


@contextmanager
def tenant_session(firm_id: uuid.UUID | None, user_id: uuid.UUID | None = None) -> Iterator[Session]:
    """Session bound to one firm; commits on success, rolls back on error."""
    engine()
    db = _SessionLocal()
    try:
        db.begin()
        set_context(db, firm_id, user_id)
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def new_session() -> Session:
    engine()
    return _SessionLocal()
