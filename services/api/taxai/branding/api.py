"""Firm branding (F-056): logo / colour theme tokens and a custom portal domain.

Custom domain flow: the admin sets `custom_domain`; we issue a verification token to publish as a DNS TXT
record at `_taxai-verify.<domain>`; POST .../verify checks it. The token embeds the firm id plus an HMAC,
so the public resolver (GET /public/branding?domain=) finds the firm from DNS without any cross-tenant
query, and a firm can never claim another firm's domain (it cannot produce that firm's TXT value).
Public resolution returns theme tokens only, never tenant data.
"""
import hashlib
import hmac
import re
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from taxai import audit
from taxai.config import get_settings
from taxai.db import set_context
from taxai.deps import Ctx, ctx, get_db
from taxai.models import Firm, utcnow

router = APIRouter(tags=["branding"])

COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
RESERVED = ("localhost", "taxai.app", "example.com")
TXT_PREFIX = "_taxai-verify."
_cache: dict[str, tuple[float, dict | None]] = {}
CACHE_SECONDS = 300


class BrandingIn(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    logo_url: str | None = Field(default=None, max_length=1000)
    primary_color: str | None = None
    accent_color: str | None = None
    custom_domain: str | None = Field(default=None, max_length=253)


def txt_records(name: str) -> list[str]:
    """DNS TXT lookup (dnspython). Replaced in tests; no network in tests."""
    import dns.exception
    import dns.resolver
    try:
        ans = dns.resolver.resolve(name, "TXT", lifetime=5)
    except (dns.exception.DNSException, OSError):
        return []
    return [b"".join(r.strings).decode(errors="replace") for r in ans]


def domain_token(firm_id: uuid.UUID, domain: str) -> str:
    sig = hmac.new(hashlib.sha256(("branding|" + get_settings().master_key).encode()).digest(),
                   f"{firm_id}|{domain}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"taxai-verify={firm_id.hex}.{sig}"


def _parse_token(value: str) -> uuid.UUID | None:
    m = re.match(r"^taxai-verify=([0-9a-f]{32})\.[0-9a-f]{32}$", value.strip())
    return uuid.UUID(m.group(1)) if m else None


def public_theme(f: Firm) -> dict:
    t = f.theme or {}
    return {"display_name": t.get("display_name") or f.name, "logo_url": t.get("logo_url"),
            "primary_color": t.get("primary_color"), "accent_color": t.get("accent_color")}


def branding_out(f: Firm, admin: bool) -> dict:
    t = f.theme or {}
    out = {**public_theme(f), "custom_domain": t.get("custom_domain"), "domain_verified": bool(t.get("domain_verified"))}
    if admin and t.get("custom_domain") and not t.get("domain_verified"):
        out["verification"] = {"type": "TXT", "name": TXT_PREFIX + t["custom_domain"],
                               "value": domain_token(f.id, t["custom_domain"]),
                               "then": "POST /v1/firm/branding/domain/verify; also CNAME the domain to the portal host"}
    return out


@router.get("/firm/branding")
def get_branding(c: Ctx = Depends(ctx)):
    return branding_out(c.db.get(Firm, c.firm_id), c.can("admin"))


@router.put("/firm/branding")
def put_branding(body: BrandingIn, c: Ctx = Depends(ctx)):
    c.require("admin")
    f = c.db.get(Firm, c.firm_id)
    if f.is_demo and body.custom_domain:
        raise HTTPException(403, "demo workspaces cannot use custom domains")
    t = dict(f.theme or {})
    before = dict(t)
    for k in ("primary_color", "accent_color"):
        v = getattr(body, k)
        if v is not None and v != "" and not COLOR.match(v):
            raise HTTPException(422, f"{k} must be a hex colour like #1A73E8")
    if body.logo_url and not body.logo_url.startswith("https://"):
        raise HTTPException(422, "logo_url must be an https URL")
    for k in ("display_name", "logo_url", "primary_color", "accent_color"):
        if k in body.model_fields_set:
            t[k] = getattr(body, k) or None
    if "custom_domain" in body.model_fields_set:
        d = (body.custom_domain or "").strip().lower().rstrip(".") or None
        if d and (not DOMAIN.match(d) or any(d == r or d.endswith("." + r) for r in RESERVED)):
            raise HTTPException(422, "custom_domain must be a domain you own, e.g. portal.yourfirm.in")
        if d != t.get("custom_domain"):
            t.update({"custom_domain": d, "domain_verified": False, "domain_verified_at": None})
    f.theme = t
    audit.record(c.db, c.firm_id, c.user_id, "firm.branding_changed", "firm", f.id, before=before, after=t)
    _cache.clear()
    return branding_out(f, True)


@router.post("/firm/branding/domain/verify")
def verify_domain(c: Ctx = Depends(ctx)):
    c.require("admin")
    f = c.db.get(Firm, c.firm_id)
    t = dict(f.theme or {})
    d = t.get("custom_domain")
    if not d:
        raise HTTPException(409, "set custom_domain first")
    expected = domain_token(f.id, d)
    found = txt_records(TXT_PREFIX + d)
    if expected not in [x.strip() for x in found]:
        audit.record(c.db, c.firm_id, c.user_id, "firm.domain_verification_failed", "firm", f.id, after={"domain": d})
        return {**branding_out(f, True), "verified": False,
                "detail": f"TXT record {TXT_PREFIX}{d} not found or does not match (DNS can take a while to update)"}
    t.update({"domain_verified": True, "domain_verified_at": utcnow().isoformat()})
    f.theme = t
    audit.record(c.db, c.firm_id, c.user_id, "firm.domain_verified", "firm", f.id, after={"domain": d})
    _cache.clear()
    return {**branding_out(f, True), "verified": True}


@router.get("/public/branding")
def resolve_branding(domain: str, db: Session = Depends(get_db, scope="function")):
    """Theme for a verified custom portal domain (used by the web app before login)."""
    d = domain.strip().lower().rstrip(".").split(":")[0]
    hit = _cache.get(d)
    if hit and hit[0] > time.time():
        theme = hit[1]
    else:
        theme = None
        for rec in txt_records(TXT_PREFIX + d):
            fid = _parse_token(rec)
            if not fid or rec.strip() != domain_token(fid, d):
                continue
            set_context(db, fid, None)
            f = db.get(Firm, fid)
            t = (f.theme or {}) if f else {}
            if f and t.get("custom_domain") == d and t.get("domain_verified"):
                theme = public_theme(f)
                break
        _cache[d] = (time.time() + CACHE_SECONDS, theme)
    if theme is None:
        raise HTTPException(404, "no verified portal for this domain")
    return theme
