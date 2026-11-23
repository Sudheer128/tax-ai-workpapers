"""F-048 public API under /v1/public/api/*: API-key auth with scopes, per-client rate limits, idempotency keys.

- API keys look like `txk_<43 url-safe chars>`; only their SHA-256 is stored. Send as
  `Authorization: Bearer txk_...` or `X-API-Key: txk_...`.
- Rate limit: Redis token bucket per client (capacity = rate_limit_per_minute, refill per second). If Redis is
  unreachable the request is allowed and marked `X-RateLimit-Status: degraded` (fail-open, logged).
- `Idempotency-Key` on POST: the first response is stored in the DB and replayed for the same key + same request;
  the same key with a different request is rejected (422); a concurrent duplicate gets 409.
"""
import hashlib
import logging
import secrets
import uuid

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from taxai import audit
from taxai.config import get_settings
from taxai.deps import Ctx, get_db
from taxai.documents.api import doc_out, ingest
from taxai.documents.scanning import ScanError
from taxai.hooks import fire
from taxai.integrations.common import engagement_txns, lookup_firm, now, sid, system_ctx, txn_out
from taxai.integrations.config import integ_settings
from taxai.integrations.models import ApiClient, ApiIdempotency
from taxai.models import Document, Engagement, Workpaper
from taxai.security import token_hash
from taxai.tenancy.api import engagement_out
from taxai.tenancy.service import get_engagement

log = logging.getLogger("taxai.integrations.public")

SCOPES = {"engagements:read", "documents:read", "documents:write", "transactions:read", "workpapers:read"}

router = APIRouter(prefix="/public/api", tags=["public-api"])


# ---------------------------------------------------------------- client management (staff, admin only)

class ApiClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    scopes: list[str]
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=10000)


def client_out(a: ApiClient) -> dict:
    return {"id": str(a.id), "name": a.name, "key_prefix": a.key_prefix, "scopes": a.scopes,
            "rate_limit_per_minute": a.rate_limit_per_minute, "active": a.active,
            "created_at": a.created_at.isoformat(), "last_used_at": a.last_used_at.isoformat() if a.last_used_at else None,
            "revoked_at": a.revoked_at.isoformat() if a.revoked_at else None}


def create_client(c: Ctx, body: ApiClientIn) -> tuple[ApiClient, str]:
    c.require("admin")
    bad = set(body.scopes) - SCOPES
    if not body.scopes or bad:
        raise HTTPException(422, f"scopes must be a non-empty subset of {sorted(SCOPES)}; unknown {sorted(bad)}")
    key = "txk_" + secrets.token_urlsafe(32)
    a = ApiClient(firm_id=c.firm_id, name=body.name, key_prefix=key[:12], token_hash=token_hash(key),
                  scopes=sorted(set(body.scopes)), created_by=c.user_id,
                  rate_limit_per_minute=body.rate_limit_per_minute or integ_settings().api_default_rate_per_minute)
    c.db.add(a)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "api_client.created", "api_client", a.id,
                 after={"name": a.name, "scopes": a.scopes, "rate_limit_per_minute": a.rate_limit_per_minute})
    return a, key


# ---------------------------------------------------------------- rate limiting

_BUCKET = """
local key = KEYS[1]
local cap = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local s = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(s[1])
local ts = tonumber(s[2])
if tokens == nil then tokens = cap; ts = now end
tokens = math.min(cap, tokens + math.max(0, now - ts) * rate)
local allowed = 0
if tokens >= 1 then tokens = tokens - 1; allowed = 1 end
redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('PEXPIRE', key, math.ceil(cap / rate * 1000) + 1000)
return {allowed, tostring(tokens)}
"""
_redis_conn = None


def _redis():
    global _redis_conn
    if _redis_conn is None:
        import redis
        _redis_conn = redis.Redis.from_url(get_settings().redis_url, socket_timeout=0.3, socket_connect_timeout=0.3)
    return _redis_conn


def take_token(client_id: uuid.UUID, per_minute: int) -> tuple[bool | None, float]:
    """(allowed, remaining). allowed=None means Redis unavailable (fail-open)."""
    try:
        allowed, remaining = _redis().eval(_BUCKET, 1, f"taxai:rl:api:{client_id}", per_minute, per_minute / 60.0)
        return bool(int(allowed)), float(remaining)
    except Exception as e:  # redis.RedisError, OSError: degrade gracefully, never take the API down
        log.warning("rate limiter unavailable, allowing request: %s", e)
        return None, -1.0


# ---------------------------------------------------------------- auth dependency (own; core deps untouched)

class ApiCtx(Ctx):
    api_client: ApiClient | None = None


def _key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key")


def need(scope: str):
    def dep(request: Request, response: Response, db: Session = Depends(get_db)) -> ApiCtx:
        key = _key(request)
        if not key or not key.startswith("txk_"):
            raise HTTPException(401, "API key required", headers={"WWW-Authenticate": "Bearer"})
        h = token_hash(key)
        firm_id = lookup_firm(db, "integ_api_client_lookup", h)
        if not firm_id:
            raise HTTPException(401, "invalid API key")
        base = system_ctx(db, firm_id, None, role="api")
        a = db.scalar(select(ApiClient).where(ApiClient.token_hash == h))
        if not a or not a.active:
            raise HTTPException(401, "API key revoked")
        if scope not in a.scopes:
            raise HTTPException(403, f"API key lacks scope '{scope}'")
        allowed, remaining = take_token(a.id, a.rate_limit_per_minute)
        response.headers["X-RateLimit-Limit"] = str(a.rate_limit_per_minute)
        if allowed is None:
            response.headers["X-RateLimit-Status"] = "degraded"
        elif not allowed:
            retry = max(1, int(60 / a.rate_limit_per_minute) + 1)
            raise HTTPException(429, "rate limit exceeded", headers={
                "Retry-After": str(retry), "X-RateLimit-Limit": str(a.rate_limit_per_minute), "X-RateLimit-Remaining": "0"})
        else:
            response.headers["X-RateLimit-Remaining"] = str(int(remaining))
        a.last_used_at = now()
        ac = ApiCtx(db=db, user_id=None, firm_id=base.firm_id, role="api", client_id=None, session_id=None)
        ac.api_client = a
        return ac
    return dep


# ---------------------------------------------------------------- read endpoints

def _wp_out(w: Workpaper) -> dict:
    return {"id": str(w.id), "engagement_id": str(w.engagement_id), "template_code": w.template_code,
            "template_version": w.template_version, "version": w.version, "status": w.status,
            "prepared_by": sid(w.prepared_by), "approved_by": sid(w.approved_by),
            "submitted_at": w.submitted_at.isoformat() if w.submitted_at else None,
            "approved_at": w.approved_at.isoformat() if w.approved_at else None, "created_at": w.created_at.isoformat()}


@router.get("/engagements")
def pub_engagements(ac: ApiCtx = Depends(need("engagements:read"))):
    return [engagement_out(e) for e in ac.db.scalars(select(Engagement).order_by(Engagement.created_at.desc()))]


@router.get("/engagements/{engagement_id}")
def pub_engagement(engagement_id: uuid.UUID, ac: ApiCtx = Depends(need("engagements:read"))):
    return engagement_out(get_engagement(ac, engagement_id))


@router.get("/engagements/{engagement_id}/documents")
def pub_documents(engagement_id: uuid.UUID, ac: ApiCtx = Depends(need("documents:read"))):
    get_engagement(ac, engagement_id)
    return [doc_out(d) for d in ac.db.scalars(select(Document).where(Document.engagement_id == engagement_id)
                                              .order_by(Document.created_at))]


@router.get("/documents/{document_id}")
def pub_document(document_id: uuid.UUID, ac: ApiCtx = Depends(need("documents:read"))):
    d = ac.db.get(Document, document_id)
    if not d:
        raise HTTPException(404, "document not found")
    return doc_out(d)


@router.get("/engagements/{engagement_id}/transactions")
def pub_transactions(engagement_id: uuid.UUID, source_kind: str | None = None,
                     ac: ApiCtx = Depends(need("transactions:read"))):
    get_engagement(ac, engagement_id)
    return [txn_out(t) for t in engagement_txns(ac.db, engagement_id) if not source_kind or t.source_kind == source_kind]


@router.get("/engagements/{engagement_id}/workpapers")
def pub_workpapers(engagement_id: uuid.UUID, ac: ApiCtx = Depends(need("workpapers:read"))):
    get_engagement(ac, engagement_id)
    return [_wp_out(w) for w in ac.db.scalars(select(Workpaper).where(Workpaper.engagement_id == engagement_id)
                                              .order_by(Workpaper.created_at))]


@router.get("/workpapers/{workpaper_id}")
def pub_workpaper(workpaper_id: uuid.UUID, ac: ApiCtx = Depends(need("workpapers:read"))):
    w = ac.db.get(Workpaper, workpaper_id)
    if not w:
        raise HTTPException(404, "workpaper not found")
    return _wp_out(w)


# ---------------------------------------------------------------- upload with idempotency

def _rl(response: Response) -> dict:
    return {k: v for k, v in response.headers.items() if k.lower().startswith("x-ratelimit")}


def _claim_key(ac: ApiCtx, key: str, method: str, path: str, req_hash: str):
    """Returns a stored response to replay, or the claimed row. Raises 422/409 on misuse/concurrency."""
    if len(key) > 200:
        raise HTTPException(422, "Idempotency-Key too long (max 200)")
    prior = ac.db.scalar(select(ApiIdempotency).where(ApiIdempotency.api_client_id == ac.api_client.id,
                                                      ApiIdempotency.key == key))
    if prior:
        if prior.request_hash != req_hash or prior.path != path:
            raise HTTPException(422, "Idempotency-Key was already used with a different request")
        if prior.status_code == 0:
            raise HTTPException(409, "a request with this Idempotency-Key is still in progress")
        return prior
    row = ApiIdempotency(firm_id=ac.firm_id, api_client_id=ac.api_client.id, key=key, method=method, path=path,
                         request_hash=req_hash, status_code=0, response={})
    try:
        with ac.db.begin_nested():
            ac.db.add(row)
            ac.db.flush()
    except IntegrityError:
        raise HTTPException(409, "a request with this Idempotency-Key is in progress")
    return row


@router.post("/engagements/{engagement_id}/documents", status_code=201)
async def pub_upload(engagement_id: uuid.UUID, request: Request, response: Response, file: UploadFile = File(...),
                     entity_id: uuid.UUID | None = Form(None),
                     idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                     ac: ApiCtx = Depends(need("documents:write"))):
    get_engagement(ac, engagement_id)
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    name = file.filename or "upload"
    path = request.url.path
    claimed = None
    if idempotency_key:
        req_hash = hashlib.sha256(b"|".join([b"POST", path.encode(), name.encode(), str(entity_id).encode(),
                                             hashlib.sha256(data).hexdigest().encode()])).hexdigest()
        claimed = _claim_key(ac, idempotency_key, "POST", path, req_hash)
        if claimed.status_code:
            return JSONResponse(claimed.response, status_code=claimed.status_code,
                                headers={**_rl(response), "Idempotent-Replayed": "true"})
    fire("before_upload", ac, engagement_id, 1)
    try:
        with ac.db.begin_nested():
            d = ingest(ac, engagement_id, name, data, "api", entity_id)
        status, body = 201, {"ok": True, "document": doc_out(d)}
        audit.record(ac.db, ac.firm_id, None, "public_api.document_uploaded", "document", d.id,
                     api_client_id=str(ac.api_client.id))
    except ScanError as e:
        status, body = 422, {"ok": False, "detail": str(e), "filename": name}
    if claimed is not None:
        claimed.status_code, claimed.response = status, body
    return JSONResponse(body, status_code=status, headers=_rl(response))
