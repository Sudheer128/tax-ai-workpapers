"""Request context: who is calling, for which firm, with which role."""
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai.db import new_session, set_context
from taxai.models import AuthSession, Membership
from taxai.security import token_hash

SESSION_COOKIE = "taxai_session"

ROLE_PERMS = {
    "firm_admin": {"read", "write", "review", "approve", "admin", "client_portal"},
    "preparer": {"read", "write"},
    "reviewer": {"read", "write", "review", "approve"},
    "client": {"client_portal"},
}


@dataclass
class Ctx:
    db: Session
    user_id: uuid.UUID
    firm_id: uuid.UUID
    role: str
    client_id: uuid.UUID | None
    session_id: uuid.UUID

    def can(self, perm: str) -> bool:
        return perm in ROLE_PERMS.get(self.role, set())

    def require(self, perm: str) -> None:
        if not self.can(perm):
            raise HTTPException(403, f"role '{self.role}' lacks permission '{perm}'")


def _token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(SESSION_COOKIE)


def get_db() -> Iterator[Session]:
    db = new_session()
    try:
        db.begin()
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def load_session(db: Session, request: Request, require_mfa: bool = True) -> AuthSession:
    tok = _token(request)
    if not tok:
        raise HTTPException(401, "not authenticated")
    s = db.scalar(select(AuthSession).where(AuthSession.token_hash == token_hash(tok)))
    if not s or s.revoked or s.expires_at < datetime.now(timezone.utc):
        raise HTTPException(401, "session expired")
    if require_mfa and not s.mfa_passed:
        raise HTTPException(401, "mfa required")
    return s


def ctx(request: Request, db: Session = Depends(get_db, scope="function")) -> Ctx:
    s = load_session(db, request)
    if not s.firm_id:
        raise HTTPException(400, "no firm selected")
    set_context(db, s.firm_id, s.user_id)
    m = db.scalar(select(Membership).where(Membership.user_id == s.user_id, Membership.firm_id == s.firm_id))
    if not m:
        raise HTTPException(403, "no membership in firm")
    return Ctx(db, s.user_id, s.firm_id, m.role, m.client_id, s.id)


def staff(c: Ctx = Depends(ctx)) -> Ctx:
    c.require("read")
    return c
