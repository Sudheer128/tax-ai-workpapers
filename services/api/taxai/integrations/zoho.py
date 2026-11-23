"""F-046 Zoho Books integration (India data centre only).

OAuth 2.0 authorization-code flow against accounts.zoho.in with least-privilege READ scopes
(ZohoBooks.settings.READ for organizations, ZohoBooks.banking.READ for bank accounts/transactions,
ZohoBooks.accountants.READ for journals). Tokens are stored encrypted (taxai.security.encrypt_str).
Sync is read-only: Zoho is never written to. Every sync writes a log whose counts and totals reconcile
fetched = created + skipped_existing.
"""
import base64
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from fastapi import HTTPException
from sqlalchemy import select

from taxai import audit
from taxai.config import get_settings
from taxai.deps import Ctx
from taxai.integrations.common import ZOHO_PARSER_VERSION, now, sid
from taxai.integrations.config import http_client, integ_settings
from taxai.integrations.models import IntegrationConsent, ZohoConnection, ZohoOAuthState, ZohoSyncLog
from taxai.integrations.money import decimal_to_paise
from taxai.models import Engagement, Transaction
from taxai.security import decrypt_str, encrypt_str, token_hash

STATE_TTL = timedelta(minutes=10)


class ZohoError(Exception):
    pass


def _cfg():
    s = integ_settings()
    if not (s.zoho_client_id and s.zoho_client_secret):
        raise HTTPException(503, "Zoho Books is not configured (TAXAI_ZOHO_CLIENT_ID / TAXAI_ZOHO_CLIENT_SECRET)")
    return s


def redirect_uri() -> str:
    s = integ_settings()
    return s.zoho_redirect_uri or f"{s.public_api_url.rstrip('/')}/v1/integrations/zoho/callback"


def _state_key() -> bytes:
    return hmac.new(base64.b64decode(get_settings().master_key), b"integ:zoho-oauth-state", hashlib.sha256).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign_state(firm_id: uuid.UUID, user_id: uuid.UUID, nonce: str) -> str:
    body = _b64(json.dumps({"f": str(firm_id), "u": str(user_id), "n": nonce}).encode())
    sig = _b64(hmac.new(_state_key(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def verify_state(state: str) -> dict:
    try:
        body, sig = state.split(".", 1)
    except ValueError:
        raise HTTPException(400, "invalid OAuth state")
    good = _b64(hmac.new(_state_key(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(good, sig):
        raise HTTPException(400, "invalid OAuth state")
    return json.loads(_unb64(body))


def connect_url(c: Ctx) -> str:
    s = _cfg()
    nonce = secrets.token_urlsafe(24)
    c.db.add(ZohoOAuthState(firm_id=c.firm_id, user_id=c.user_id, nonce_hash=token_hash(nonce),
                            expires_at=now() + STATE_TTL))
    q = {"scope": s.zoho_scopes, "client_id": s.zoho_client_id, "response_type": "code",
         "redirect_uri": redirect_uri(), "access_type": "offline", "prompt": "consent",
         "state": sign_state(c.firm_id, c.user_id, nonce)}
    return f"{s.zoho_accounts_url.rstrip('/')}/oauth/v2/auth?{urlencode(q)}"


def _json(resp) -> dict:
    try:
        return json.loads(resp.content, parse_float=Decimal)
    except ValueError:
        raise ZohoError(f"Zoho returned non-JSON (HTTP {resp.status_code})")


def _token_request(params: dict) -> dict:
    s = _cfg()
    with http_client() as h:
        r = h.post(f"{s.zoho_accounts_url.rstrip('/')}/oauth/v2/token",
                   data={**params, "client_id": s.zoho_client_id, "client_secret": s.zoho_client_secret})
    body = _json(r)
    if r.status_code != 200 or "error" in body or "access_token" not in body:
        raise ZohoError(f"token request failed: {body.get('error', r.status_code)}")
    return body


def _check_domains(accounts_server: str | None, api_domain: str | None) -> None:
    s = integ_settings()
    if accounts_server and accounts_server.rstrip("/") != s.zoho_accounts_url.rstrip("/"):
        raise HTTPException(400, "only the Zoho India data centre (accounts.zoho.in) is supported")
    if api_domain and api_domain.rstrip("/") != s.zoho_api_url.rstrip("/"):
        raise HTTPException(400, "Zoho API domain is outside the India data centre")


def complete_callback(db, code: str, state: str, accounts_server: str | None) -> ZohoConnection:
    from taxai.integrations.common import system_ctx
    st = verify_state(state)
    firm_id, user_id = uuid.UUID(st["f"]), uuid.UUID(st["u"])
    system_ctx(db, firm_id, user_id, role="firm_admin")  # tenant context from the signed state
    row = db.scalar(select(ZohoOAuthState).where(ZohoOAuthState.nonce_hash == token_hash(st["n"])))
    if not row or row.used or row.expires_at < now():
        raise HTTPException(400, "OAuth state expired or already used")
    row.used = True
    _check_domains(accounts_server, None)
    try:
        tok = _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri()})
    except ZohoError as e:
        raise HTTPException(502, str(e))
    _check_domains(None, tok.get("api_domain"))
    granted = tok.get("scope") or _cfg().zoho_scopes
    if any(not sc.strip().endswith(".READ") for sc in granted.replace(",", " ").split()):
        raise HTTPException(400, "refusing a Zoho token with write scopes; read-only scopes are required")
    old = db.scalars(select(ZohoConnection).where(ZohoConnection.status == "active"))
    for o in old:
        o.status = "replaced"
    consent = IntegrationConsent(firm_id=firm_id, user_id=user_id, source="zoho",
                                 scope=f"Zoho Books read-only: {granted}")
    db.add(consent)
    db.flush()
    conn = ZohoConnection(
        firm_id=firm_id, accounts_server=_cfg().zoho_accounts_url, api_domain=tok.get("api_domain") or _cfg().zoho_api_url,
        scopes=granted, access_token_enc=encrypt_str(tok["access_token"]),
        refresh_token_enc=encrypt_str(tok["refresh_token"]) if tok.get("refresh_token") else None,
        access_expires_at=now() + timedelta(seconds=int(tok.get("expires_in", 3600))), connected_by=user_id,
        consent_id=consent.id)
    db.add(conn)
    db.flush()
    try:
        conn.organizations = [{"organization_id": str(o["organization_id"]), "name": o.get("name")}
                              for o in ZohoClient(db, conn).get("/books/v3/organizations").get("organizations", [])]
    except ZohoError as e:
        conn.status = "error"
        audit.record(db, firm_id, user_id, "zoho.connect_failed", "zoho_connection", conn.id, after={"error": str(e)})
        return conn
    audit.record(db, firm_id, user_id, "zoho.connected", "zoho_connection", conn.id,
                 after={"scopes": granted, "organizations": len(conn.organizations)})
    return conn


class ZohoClient:
    """Read-only Zoho Books v3 client. Auth header: `Authorization: Zoho-oauthtoken <token>`."""

    def __init__(self, db, conn: ZohoConnection):
        self.db, self.conn = db, conn

    def _refresh(self) -> None:
        if not self.conn.refresh_token_enc:
            raise ZohoError("access token expired and no refresh token; reconnect Zoho")
        tok = _token_request({"grant_type": "refresh_token", "refresh_token": decrypt_str(self.conn.refresh_token_enc)})
        self.conn.access_token_enc = encrypt_str(tok["access_token"])
        self.conn.access_expires_at = now() + timedelta(seconds=int(tok.get("expires_in", 3600)))

    def get(self, path: str, params: dict | None = None) -> dict:
        if self.conn.access_expires_at <= now() + timedelta(seconds=60):
            self._refresh()
        for attempt in (1, 2):
            with http_client() as h:
                r = h.get(f"{self.conn.api_domain.rstrip('/')}{path}", params=params or {},
                          headers={"Authorization": f"Zoho-oauthtoken {decrypt_str(self.conn.access_token_enc)}"})
            if r.status_code == 401 and attempt == 1:
                self._refresh()
                continue
            body = _json(r)
            if r.status_code == 429:
                raise ZohoError("Zoho rate limit reached (HTTP 429); retry later")
            if r.status_code != 200 or body.get("code", 0) != 0:
                raise ZohoError(f"Zoho API error on {path}: HTTP {r.status_code} code {body.get('code')} "
                                f"{body.get('message', '')}".strip())
            return body
        raise ZohoError("Zoho authentication failed")

    def pages(self, path: str, key: str, params: dict) -> list[dict]:
        out, page = [], 1
        while True:
            body = self.get(path, {**params, "page": page, "per_page": 200})
            out += body.get(key, [])
            if not body.get("page_context", {}).get("has_more_page"):
                return out
            page += 1
            if page > 500:
                raise ZohoError("too many pages")


def active_connection(db) -> ZohoConnection:
    conn = db.scalar(select(ZohoConnection).where(ZohoConnection.status == "active")
                     .order_by(ZohoConnection.created_at.desc()).limit(1))
    if not conn:
        raise HTTPException(409, "Zoho Books is not connected for this firm")
    return conn


def connection_out(conn: ZohoConnection | None) -> dict:
    if not conn:
        return {"connected": False}
    return {"connected": conn.status == "active", "id": str(conn.id), "status": conn.status, "scopes": conn.scopes,
            "api_domain": conn.api_domain, "organizations": conn.organizations, "connected_by": sid(conn.connected_by),
            "created_at": conn.created_at.isoformat()}


def disconnect(c: Ctx) -> None:
    conn = active_connection(c.db)
    if conn.refresh_token_enc:
        try:
            with http_client() as h:
                h.post(f"{conn.accounts_server.rstrip('/')}/oauth/v2/token/revoke",
                       params={"token": decrypt_str(conn.refresh_token_enc)})
        except Exception:  # best effort; tokens are deleted locally regardless
            pass
    conn.status, conn.access_token_enc, conn.refresh_token_enc = "revoked", encrypt_str("revoked"), None
    if conn.consent_id:
        consent = c.db.get(IntegrationConsent, conn.consent_id)
        if consent and not consent.revoked_at:
            consent.revoked_at, consent.revoked_by = now(), c.user_id
    audit.record(c.db, c.firm_id, c.user_id, "zoho.disconnected", "zoho_connection", conn.id)


# ---------------------------------------------------------------- sync

def fy_range(fy: str) -> tuple[date, date]:
    y = int(fy[:4])
    return date(y, 4, 1), date(y + 1, 3, 31)


def _paise(v) -> int:
    d = v if isinstance(v, Decimal) else Decimal(str(v))
    return abs(decimal_to_paise(d))


def _dir(v: str | None) -> str:
    if v in ("debit", "credit"):
        return "dr" if v == "debit" else "cr"
    raise ZohoError(f"unexpected debit_or_credit {v!r}")


def _in_range(d: str | None, lo: date, hi: date) -> bool:
    if not d:
        return True
    x = date.fromisoformat(d[:10])
    return lo <= x <= hi


def _jsonable(o):
    if isinstance(o, Decimal):
        return str(o)
    raise TypeError


def sync(c: Ctx, engagement: Engagement, organization_id: str | None, date_from: date | None, date_to: date | None,
         include: list[str]) -> ZohoSyncLog:
    conn = active_connection(c.db)
    orgs = [o["organization_id"] for o in conn.organizations or []]
    org = organization_id or (orgs[0] if orgs else None)
    if not org or (orgs and org not in orgs):
        raise HTTPException(422, "organization_id is not one of the connected Zoho organizations")
    lo, hi = fy_range(engagement.financial_year)
    lo, hi = date_from or lo, date_to or hi
    log = ZohoSyncLog(firm_id=c.firm_id, engagement_id=engagement.id, connection_id=conn.id, organization_id=org,
                      created_by=c.user_id, params={"date_from": lo.isoformat(), "date_to": hi.isoformat(),
                                                    "include": include})
    c.db.add(log)
    c.db.flush()
    client = ZohoClient(c.db, conn)
    snapshot = {"source": "zoho_books", "organization_id": org, "fetched_at": now().isoformat(),
                "sync_log_id": str(log.id), "date_from": lo.isoformat(), "date_to": hi.isoformat(),
                "bankaccounts": [], "banktransactions": [], "journals": []}
    try:  # fetch everything first; nothing is written unless the whole pull succeeds
        if "bank" in include:
            accts = client.pages("/books/v3/bankaccounts", "bankaccounts", {"organization_id": org})
            snapshot["bankaccounts"] = accts
            for a in accts:
                txns = client.pages("/books/v3/banktransactions", "banktransactions",
                                    {"organization_id": org, "account_id": a["account_id"],
                                     "date_start": lo.isoformat(), "date_end": hi.isoformat()})
                for t in txns:
                    if _in_range(t.get("date"), lo, hi):
                        snapshot["banktransactions"].append({**t, "_account_name": a.get("account_name"),
                                                             "_account_id": a["account_id"]})
        if "journals" in include:
            heads = client.pages("/books/v3/journals", "journals",
                                 {"organization_id": org, "date_start": lo.isoformat(), "date_end": hi.isoformat()})
            for j in heads:
                if _in_range(j.get("journal_date"), lo, hi):
                    snapshot["journals"].append(client.get(f"/books/v3/journals/{j['journal_id']}",
                                                           {"organization_id": org}).get("journal", j))
    except ZohoError as e:
        log.status, log.errors, log.finished_at = "failed", [{"error": str(e)}], now()
        audit.record(c.db, c.firm_id, c.user_id, "zoho.sync_failed", "zoho_sync", log.id, after={"error": str(e)})
        return log

    from taxai.documents.api import ingest
    data = json.dumps(snapshot, default=_jsonable, indent=1, sort_keys=True).encode()
    doc = ingest(c, engagement.id, f"zoho-books-{org}-{now().strftime('%Y%m%dT%H%M%S')}.json", data, "zoho")
    log.document_id = doc.id
    existing = {(t.extra or {}).get("zoho_id") for t in c.db.scalars(
        select(Transaction).where(Transaction.engagement_id == engagement.id,
                                  Transaction.parser_version == ZOHO_PARSER_VERSION))}
    counts = {"bank_accounts": len(snapshot["bankaccounts"]), "bank_transactions_fetched": 0,
              "journals_fetched": len(snapshot["journals"]), "journal_lines_fetched": 0,
              "created": 0, "skipped_existing": 0, "errors": 0}
    totals = {k: 0 for k in ("fetched_dr_paise", "fetched_cr_paise", "created_dr_paise", "created_cr_paise",
                             "skipped_dr_paise", "skipped_cr_paise")}
    errors = []
    rows = []
    for i, t in enumerate(snapshot["banktransactions"]):
        counts["bank_transactions_fetched"] += 1
        try:
            rows.append((f"banktxn:{t['transaction_id']}", f"banktransactions[{i}]", {
                "source_kind": "ledger", "txn_date": date.fromisoformat(t["date"][:10]) if t.get("date") else None,
                "description": t.get("description") or t.get("payee") or "", "amount_paise": _paise(t["amount"]),
                "direction": _dir(t.get("debit_or_credit")), "counterparty": t.get("payee") or None,
                "reference": t.get("reference_number") or None, "account_code": t.get("_account_name"),
            }, {"type": "bank_transaction", "transaction_id": str(t["transaction_id"]),
                "account_id": str(t.get("_account_id")), "transaction_type": t.get("transaction_type"),
                "status": t.get("status")}))
        except (ZohoError, KeyError, ValueError, ArithmeticError) as e:
            counts["errors"] += 1
            errors.append({"path": f"banktransactions[{i}]", "error": f"{type(e).__name__}: {e}"})
    for i, j in enumerate(snapshot["journals"]):
        lines = j.get("line_items") or []
        try:
            jdr = sum(_paise(li["amount"]) for li in lines if li.get("debit_or_credit") == "debit")
            jcr = sum(_paise(li["amount"]) for li in lines if li.get("debit_or_credit") == "credit")
            if jdr != jcr:
                raise ZohoError(f"journal {j.get('entry_number')} unbalanced ({jdr} vs {jcr})")
            for k, li in enumerate(lines):
                counts["journal_lines_fetched"] += 1
                rows.append((f"journal:{j['journal_id']}:{li.get('line_id') or k}", f"journals[{i}].line_items[{k}]", {
                    "source_kind": "ledger",
                    "txn_date": date.fromisoformat(j["journal_date"][:10]) if j.get("journal_date") else None,
                    "description": li.get("description") or j.get("notes") or "", "amount_paise": _paise(li["amount"]),
                    "direction": _dir(li.get("debit_or_credit")), "reference": j.get("entry_number") or j.get("reference_number"),
                    "account_code": li.get("account_name"),
                }, {"type": "journal_line", "journal_id": str(j["journal_id"]), "line_id": sid(li.get("line_id")),
                    "account_id": sid(li.get("account_id"))}))
        except (ZohoError, KeyError, ValueError, ArithmeticError) as e:
            counts["errors"] += 1
            errors.append({"path": f"journals[{i}]", "error": f"{type(e).__name__}: {e}"})
    for n, (zid, path, vals, meta) in enumerate(rows, start=1):
        d = vals["direction"]
        totals[f"fetched_{d}_paise"] += vals["amount_paise"]
        if zid in existing:
            counts["skipped_existing"] += 1
            totals[f"skipped_{d}_paise"] += vals["amount_paise"]
            continue
        existing.add(zid)
        c.db.add(Transaction(firm_id=c.firm_id, engagement_id=engagement.id, document_id=doc.id, row_index=n,
                             parser_version=ZOHO_PARSER_VERSION,
                             extra={"zoho_id": zid, "zoho": {**meta, "organization_id": org},
                                    "provenance": {"document_path": path, "sync_log_id": str(log.id)}}, **vals))
        counts["created"] += 1
        totals[f"created_{d}_paise"] += vals["amount_paise"]
    c.db.flush()
    fetched = len(rows)
    log.reconciled = (counts["errors"] == 0 and fetched == counts["created"] + counts["skipped_existing"]
                      and all(totals[f"fetched_{d}_paise"] == totals[f"created_{d}_paise"] + totals[f"skipped_{d}_paise"]
                              for d in ("dr", "cr")))
    log.counts, log.totals, log.errors = counts, totals, errors
    log.status, log.finished_at = ("done" if not errors else "partial"), now()
    audit.record(c.db, c.firm_id, c.user_id, "zoho.synced", "zoho_sync", log.id,
                 after={"created": counts["created"], "skipped": counts["skipped_existing"], "reconciled": log.reconciled})
    return log


def sync_out(log: ZohoSyncLog) -> dict:
    return {"id": str(log.id), "engagement_id": str(log.engagement_id), "organization_id": log.organization_id,
            "document_id": sid(log.document_id), "status": log.status, "counts": log.counts, "totals": log.totals,
            "reconciled": log.reconciled, "errors": log.errors, "params": log.params,
            "started_at": log.started_at.isoformat(), "finished_at": log.finished_at.isoformat() if log.finished_at else None}

