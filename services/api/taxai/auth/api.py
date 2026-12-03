"""Authentication, MFA and membership (F-051). Sessions work as a cookie (web) or bearer token (mobile)."""
import re
import time
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from taxai import audit
from taxai.auth.models import Invitation
from taxai.config import get_settings
from taxai.db import set_context
from taxai.deps import SESSION_COOKIE, Ctx, ctx, get_db, load_session
from taxai.models import AuthSession, Firm, Membership, User
from taxai.security import (
    decrypt_str, encrypt_str, hash_password, new_token, new_totp_secret, token_hash, totp_uri,
    verify_password, verify_totp,
)

router = APIRouter(prefix="/auth", tags=["auth"])

ROLES = {"firm_admin", "preparer", "reviewer", "client"}
_failures: dict[str, list[float]] = defaultdict(list)  # per-process brute-force throttle


class SignupIn(BaseModel):
    firm_name: str = Field(min_length=2, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=10, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class CodeIn(BaseModel):
    code: str


class InviteIn(BaseModel):
    email: EmailStr
    role: str
    client_id: uuid.UUID | None = None


class AcceptIn(BaseModel):
    token: str
    name: str
    password: str = Field(min_length=10, max_length=200)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] + "-" + uuid.uuid4().hex[:6]


def _issue(db: Session, response: Response, user: User, firm_id: uuid.UUID | None, mfa_passed: bool) -> dict:
    tok = new_token()
    s = AuthSession(
        token_hash=token_hash(tok), user_id=user.id, firm_id=firm_id, mfa_passed=mfa_passed,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=get_settings().session_ttl_hours),
    )
    db.add(s)
    secure = get_settings().env != "dev"
    response.set_cookie(SESSION_COOKIE, tok, httponly=True, samesite="lax", secure=secure,
                        max_age=get_settings().session_ttl_hours * 3600)
    return {"token": tok, "mfa_passed": mfa_passed}


def _mfa_off() -> bool:
    s = get_settings()
    return s.mfa_disabled and s.env != "prod"


def _firm_requires_mfa(db: Session, firm_id: uuid.UUID | None) -> bool:
    if not firm_id:
        return True
    f = db.get(Firm, firm_id)
    return bool(f and not f.is_demo and f.settings.get("require_mfa", True))


@router.post("/signup")
def signup(body: SignupIn, response: Response, db: Session = Depends(get_db, scope="function")):
    if db.scalar(select(User).where(User.email == body.email.lower())):
        raise HTTPException(409, "email already registered")
    user = User(email=body.email.lower(), name=body.name, password_hash=hash_password(body.password))
    firm = Firm(name=body.firm_name, slug=_slug(body.firm_name),
                settings={"require_mfa": True, "four_eyes": True, "ai_enabled": True})
    db.add_all([user, firm])
    db.flush()
    set_context(db, firm.id, user.id)
    db.add(Membership(firm_id=firm.id, user_id=user.id, role="firm_admin"))
    audit.record(db, firm.id, user.id, "firm.created", "firm", firm.id, after={"name": firm.name})
    out = _issue(db, response, user, firm.id, mfa_passed=_mfa_off())
    return {**out, "firm_id": str(firm.id), "mfa_enroll_required": not _mfa_off()}


@router.post("/login")
def login(body: LoginIn, response: Response, db: Session = Depends(get_db, scope="function")):
    email = body.email.lower()
    recent = [t for t in _failures[email] if t > time.time() - 900]
    _failures[email] = recent
    if len(recent) >= 5:
        raise HTTPException(429, "too many failed attempts; try again later")
    user = db.scalar(select(User).where(User.email == email))
    if not user or not verify_password(user.password_hash, body.password):
        _failures[email].append(time.time())
        raise HTTPException(401, "invalid email or password")
    set_context(db, None, user.id)
    m = db.scalar(select(Membership).where(Membership.user_id == user.id).order_by(Membership.created_at))
    firm_id = m.firm_id if m else None
    needs = not _mfa_off() and (user.mfa_enabled or _firm_requires_mfa(db, firm_id))
    out = _issue(db, response, user, firm_id, mfa_passed=not needs)
    return {**out, "firm_id": str(firm_id) if firm_id else None,
            "mfa_required": needs and user.mfa_enabled, "mfa_enroll_required": needs and not user.mfa_enabled}


@router.post("/mfa/setup")
def mfa_setup(request: Request, db: Session = Depends(get_db, scope="function")):
    s = load_session(db, request, require_mfa=False)
    user = db.get(User, s.user_id)
    if user.mfa_enabled:
        raise HTTPException(409, "mfa already enabled")
    secret = new_totp_secret()
    user.mfa_secret_enc = encrypt_str(secret)
    return {"secret": secret, "otpauth_uri": totp_uri(secret, user.email)}


@router.post("/mfa/enable")
def mfa_enable(body: CodeIn, request: Request, db: Session = Depends(get_db, scope="function")):
    s = load_session(db, request, require_mfa=False)
    user = db.get(User, s.user_id)
    if not user.mfa_secret_enc or not verify_totp(decrypt_str(user.mfa_secret_enc), body.code):
        raise HTTPException(400, "invalid code")
    user.mfa_enabled = True
    s.mfa_passed = True
    if s.firm_id:
        set_context(db, s.firm_id, user.id)
        audit.record(db, s.firm_id, user.id, "user.mfa_enabled", "user", user.id)
    return {"mfa_enabled": True}


@router.post("/mfa/verify")
def mfa_verify(body: CodeIn, request: Request, db: Session = Depends(get_db, scope="function")):
    s = load_session(db, request, require_mfa=False)
    user = db.get(User, s.user_id)
    if not user.mfa_enabled or not verify_totp(decrypt_str(user.mfa_secret_enc), body.code):
        raise HTTPException(400, "invalid code")
    s.mfa_passed = True
    return {"mfa_passed": True}


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db, scope="function")):
    s = load_session(db, request, require_mfa=False)
    s.revoked = True
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@router.get("/me")
def me(c: Ctx = Depends(ctx)):
    user = c.db.get(User, c.user_id)
    firms = c.db.execute(text(
        "select m.firm_id, m.role, f.name from memberships m join firms f on f.id = m.firm_id where m.user_id = :u"
    ), {"u": c.user_id}).all()
    firm = c.db.get(Firm, c.firm_id)
    return {
        "user": {"id": str(user.id), "email": user.email, "name": user.name, "mfa_enabled": user.mfa_enabled},
        "firm": {"id": str(firm.id), "name": firm.name, "is_demo": firm.is_demo, "settings": firm.settings, "theme": firm.theme},
        "role": c.role, "client_id": str(c.client_id) if c.client_id else None,
        "firms": [{"id": str(f), "role": r, "name": n} for f, r, n in firms],
    }


@router.post("/switch-firm/{firm_id}")
def switch_firm(firm_id: uuid.UUID, request: Request, db: Session = Depends(get_db, scope="function")):
    s = load_session(db, request)
    set_context(db, None, s.user_id)
    if not db.scalar(select(Membership).where(Membership.user_id == s.user_id, Membership.firm_id == firm_id)):
        raise HTTPException(403, "not a member of that firm")
    s.firm_id = firm_id
    return {"firm_id": str(firm_id)}


@router.post("/invitations")
def invite(body: InviteIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    if body.role not in ROLES:
        raise HTTPException(422, "unknown role")
    if body.role == "client" and not body.client_id:
        raise HTTPException(422, "client invitations need client_id")
    tok = new_token()
    inv = Invitation(firm_id=c.firm_id, email=body.email.lower(), role=body.role, client_id=body.client_id,
                     token_hash=token_hash(tok), invited_by=c.user_id,
                     expires_at=datetime.now(timezone.utc) + timedelta(days=7))
    c.db.add(inv)
    c.db.flush()  # assign inv.id before it is audited and returned
    audit.record(c.db, c.firm_id, c.user_id, "member.invited", "invitation", inv.id, after={"email": inv.email, "role": inv.role})
    # The token is delivered by email (outbox) in production; returned here for the admin UI.
    return {"invitation_id": str(inv.id), "token": tok}


@router.post("/accept-invite")
def accept_invite(body: AcceptIn, response: Response, db: Session = Depends(get_db, scope="function")):
    # Invitation lookup is by unguessable token (narrow SECURITY DEFINER function);
    # tenant context is set once the firm is known.
    inv_firm = db.execute(text("select firm_id from invitation_lookup(:h)"), {"h": token_hash(body.token)}).scalar()
    if not inv_firm:
        raise HTTPException(404, "invitation not found")
    set_context(db, inv_firm, None)
    inv = db.scalar(select(Invitation).where(Invitation.token_hash == token_hash(body.token)))
    if not inv or inv.used or inv.expires_at < datetime.now(timezone.utc):
        raise HTTPException(410, "invitation expired or used")
    user = db.scalar(select(User).where(User.email == inv.email))
    if user is None:
        user = User(email=inv.email, name=body.name, password_hash=hash_password(body.password))
        db.add(user)
        db.flush()
    set_context(db, inv.firm_id, user.id)
    db.add(Membership(firm_id=inv.firm_id, user_id=user.id, role=inv.role, client_id=inv.client_id))
    inv.used = True
    audit.record(db, inv.firm_id, user.id, "member.joined", "user", user.id, after={"role": inv.role})
    needs = not _mfa_off() and (user.mfa_enabled or _firm_requires_mfa(db, inv.firm_id))
    out = _issue(db, response, user, inv.firm_id, mfa_passed=not needs)
    return {**out, "firm_id": str(inv.firm_id), "mfa_enroll_required": needs and not user.mfa_enabled,
            "mfa_required": needs and user.mfa_enabled}
