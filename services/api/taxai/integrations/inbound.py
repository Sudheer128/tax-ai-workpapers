"""F-008 email / cloud ingestion.

- Each engagement gets an unguessable forwarding address  e-<24 base32 chars>@<TAXAI_INBOUND_EMAIL_DOMAIN>
  (120 bits of randomness; only its SHA-256 is used for lookup).
- POST /v1/inbound/email receives the provider webhook (HMAC-signed), parses MIME attachments and feeds them
  to the shared `ingest(..., source="email")`.
- Wrong-client detection: a PAN (or another client's name) in the document - or, failing that, in the email -
  that does not match the engagement's client => the file is HELD for a person to assign. Never auto-assigned.
- Exact duplicates are flagged by core ingest (status "duplicate") and recorded on the inbound item.
- Every source needs an explicit, revocable consent record.
"""
import base64
import email
import email.policy
import hashlib
import hmac
import re
import secrets
import time
import uuid

from fastapi import HTTPException
from sqlalchemy import select

from taxai import audit
from taxai.deps import Ctx
from taxai.documents.scanning import ScanError, scan
from taxai.integrations.cloud import RemoteFile
from taxai.integrations.common import now, sid
from taxai.integrations.config import integ_settings
from taxai.integrations.models import InboundEmail, InboundItem, InboxAddress, IntegrationConsent
from taxai.models import Client, Engagement, Entity
from taxai.security import decrypt_str, encrypt_str, token_hash
from taxai.storage import object_key, store

PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
CONSENT_SOURCES = {"email", "drive", "outlook", "zoho"}
MAX_ATTACHMENTS = 25


# ---------------------------------------------------------------- consent

def grant_consent(c: Ctx, source: str, engagement_id: uuid.UUID | None, scope: str) -> IntegrationConsent:
    if source not in CONSENT_SOURCES:
        raise HTTPException(422, f"source must be one of {sorted(CONSENT_SOURCES)}")
    cs = IntegrationConsent(firm_id=c.firm_id, user_id=c.user_id, source=source, engagement_id=engagement_id, scope=scope)
    c.db.add(cs)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "consent.granted", "integration_consent", cs.id,
                 after={"source": source, "engagement_id": engagement_id, "scope": scope})
    return cs


def active_consent(db, source: str, user_id: uuid.UUID | None = None) -> IntegrationConsent | None:
    q = select(IntegrationConsent).where(IntegrationConsent.source == source, IntegrationConsent.revoked_at.is_(None))
    if user_id:
        q = q.where(IntegrationConsent.user_id == user_id)
    return db.scalar(q.order_by(IntegrationConsent.granted_at.desc()).limit(1))


def consent_out(cs: IntegrationConsent) -> dict:
    return {"id": str(cs.id), "source": cs.source, "user_id": sid(cs.user_id), "engagement_id": sid(cs.engagement_id),
            "scope": cs.scope, "granted_at": cs.granted_at.isoformat(),
            "revoked_at": cs.revoked_at.isoformat() if cs.revoked_at else None, "active": cs.revoked_at is None}


def revoke_consent(c: Ctx, consent_id: uuid.UUID) -> IntegrationConsent:
    cs = c.db.get(IntegrationConsent, consent_id)
    if not cs:
        raise HTTPException(404, "consent not found")
    if cs.user_id != c.user_id and not c.can("admin"):
        raise HTTPException(403, "only the granting user or an admin can revoke this consent")
    if cs.revoked_at is None:
        cs.revoked_at, cs.revoked_by = now(), c.user_id
        if cs.source == "email":
            for ib in c.db.scalars(select(InboxAddress).where(InboxAddress.consent_id == cs.id)):
                ib.active = False
        audit.record(c.db, c.firm_id, c.user_id, "consent.revoked", "integration_consent", cs.id)
    return cs


# ---------------------------------------------------------------- inbox addresses

def _address(token: str) -> str:
    return f"e-{token}@{integ_settings().inbound_email_domain}"


def _new_token() -> str:
    return base64.b32encode(secrets.token_bytes(15)).decode().lower()  # 24 chars, 120 bits


def inbox_out(ib: InboxAddress) -> dict:
    return {"id": str(ib.id), "engagement_id": str(ib.engagement_id), "address": _address(decrypt_str(ib.token_enc)),
            "active": ib.active, "consent_id": sid(ib.consent_id), "created_at": ib.created_at.isoformat()}


def get_or_create_inbox(c: Ctx, engagement: Engagement, rotate: bool = False) -> InboxAddress:
    ib = c.db.scalar(select(InboxAddress).where(InboxAddress.engagement_id == engagement.id, InboxAddress.active.is_(True)))
    if ib and not rotate:
        return ib
    c.require("write")
    if ib:
        ib.active = False
        audit.record(c.db, c.firm_id, c.user_id, "inbox.rotated", "inbox_address", ib.id)
    consent = grant_consent(c, "email", engagement.id,
                            "Forwarding inbox: files emailed to this address are added to the engagement after "
                            "virus scan, duplicate and wrong-client checks")
    tok = _new_token()
    ib = InboxAddress(firm_id=c.firm_id, engagement_id=engagement.id, token_hash=token_hash(tok),
                      token_enc=encrypt_str(tok), consent_id=consent.id, created_by=c.user_id)
    c.db.add(ib)
    c.db.flush()
    audit.record(c.db, c.firm_id, c.user_id, "inbox.created", "inbox_address", ib.id,
                 after={"engagement_id": engagement.id})
    return ib


def tokens_in(addresses: list[str]) -> list[str]:
    dom = re.escape(integ_settings().inbound_email_domain.lower())
    out = []
    for a in addresses:
        for m in re.finditer(rf"\be-([a-z2-7]{{24}})@{dom}\b", a.lower()):
            if m.group(1) not in out:
                out.append(m.group(1))
    return out


# ---------------------------------------------------------------- webhook signatures

def verify_generic(body: bytes, timestamp: str | None, signature: str | None) -> None:
    """Generic raw-MIME relay: X-TaxAI-Timestamp + X-TaxAI-Signature: sha256=hex(HMAC(secret, ts + "." + body))."""
    secret = integ_settings().inbound_webhook_secret
    if not secret:
        raise HTTPException(503, "inbound email is not configured (TAXAI_INBOUND_WEBHOOK_SECRET)")
    if not timestamp or not signature:
        raise HTTPException(401, "missing signature")
    _check_skew(timestamp)
    good = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(f"sha256={good}", signature.strip()):
        raise HTTPException(401, "bad signature")


def verify_mailgun(timestamp: str | None, tok: str | None, signature: str | None) -> None:
    """Mailgun: signature = hex(HMAC-SHA256(signing_key, timestamp + token))."""
    key = integ_settings().mailgun_signing_key
    if not key:
        raise HTTPException(503, "Mailgun inbound is not configured (TAXAI_MAILGUN_SIGNING_KEY)")
    if not (timestamp and tok and signature):
        raise HTTPException(401, "missing signature")
    _check_skew(timestamp)
    good = hmac.new(key.encode(), (timestamp + tok).encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, signature):
        raise HTTPException(401, "bad signature")


def _check_skew(ts: str) -> None:
    try:
        t = int(ts)
    except ValueError:
        raise HTTPException(401, "bad timestamp")
    if abs(time.time() - t) > integ_settings().inbound_max_skew_seconds:
        raise HTTPException(401, "stale or future timestamp (replay protection)")


# ---------------------------------------------------------------- MIME

def parse_mime(raw: bytes) -> dict:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    rcpts = []
    for h in ("To", "Cc", "Delivered-To", "X-Original-To", "X-Forwarded-To", "Envelope-To"):
        for v in msg.get_all(h, []) or []:
            rcpts.append(str(v))
    body_text = ""
    files = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        fname = part.get_filename()
        disp = part.get_content_disposition()
        if fname or disp == "attachment":
            data = part.get_payload(decode=True) or b""
            files.append({"filename": fname or "attachment", "data": data})
        elif part.get_content_type() == "text/plain" and not body_text:
            try:
                body_text = part.get_content()
            except (LookupError, UnicodeDecodeError):
                body_text = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore")
    return {"message_id": str(msg.get("Message-ID") or "")[:500] or None, "sender": str(msg.get("From") or "")[:320] or None,
            "subject": str(msg.get("Subject") or "")[:500], "recipients": rcpts, "text": body_text[:20000],
            "files": files[:MAX_ATTACHMENTS], "attachment_count": len(files)}


# ---------------------------------------------------------------- wrong-client detection

def document_text(filename: str, mime: str, data: bytes) -> str | None:
    """Plain text for identity checks (sandboxed for PDFs/workbooks). None = cannot read (e.g. images)."""
    from taxai.sandbox import SandboxError, run
    try:
        if mime == "application/pdf":
            out = run("pdf_extract", data)
            return "\n".join(p["text"] for p in out["pages"][:10])
        if mime.endswith("spreadsheetml.sheet"):
            out = run("xlsx_read", data)
            return "\n".join(" ".join(str(v) for v in r if v is not None)
                             for s in out["sheets"] for r in s["rows"][:2000])
        if mime.startswith("text/") or mime in ("application/json", "application/xml"):
            return data[:2_000_000].decode("utf-8", "ignore")
    except SandboxError:
        return None
    return None


def _has_name(text: str, name: str) -> bool:
    toks = [t for t in re.sub(r"[^a-z0-9 ]", " ", name.lower()).split() if len(t) > 1]
    if not toks or len(" ".join(toks)) < 5:
        return False
    hay = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower()).split()) + " "
    return f" {' '.join(toks)} " in hay


def _identity(db, engagement: Engagement):
    client = db.get(Client, engagement.client_id)
    own_pans = {p for p in [client.pan] + [e.pan for e in db.scalars(select(Entity).where(Entity.client_id == client.id))] if p}
    others = [cl for cl in db.scalars(select(Client).where(Client.id != client.id))]
    return client, own_pans, others


def _judge(text: str, client: Client, own_pans: set, others: list[Client]) -> dict | None:
    """Returns a verdict dict if the text carries identity evidence, else None."""
    pans = sorted(set(PAN_RE.findall(text.upper())))
    if pans:
        if own_pans & set(pans):
            return {"verdict": "match", "pans_found": pans, "basis": "pan"}
        other = next((o for o in others if o.pan and o.pan in pans), None)
        return {"verdict": "mismatch", "pans_found": pans, "basis": "pan",
                "suggested_client_id": sid(other.id) if other else None,
                "suggested_client_name": other.name if other else None,
                "detail": f"PAN {', '.join(pans)} does not belong to {client.name}"}
    own = _has_name(text, client.name)
    hits = [o for o in others if _has_name(text, o.name)]
    if own:
        return {"verdict": "match", "names_found": [client.name], "basis": "name"}
    if hits:
        return {"verdict": "mismatch", "names_found": [o.name for o in hits], "basis": "name",
                "suggested_client_id": str(hits[0].id), "suggested_client_name": hits[0].name,
                "detail": f"document names {hits[0].name}, not {client.name}"}
    return None


def detect_client(db, engagement: Engagement, doc_text: str | None, email_text: str) -> dict:
    client, own_pans, others = _identity(db, engagement)
    if doc_text:
        v = _judge(doc_text, client, own_pans, others)
        if v:
            return {**v, "evidence": "document"}
    if email_text:
        v = _judge(email_text, client, own_pans, others)
        if v:
            return {**v, "evidence": "email"}
    return {"verdict": "unknown", "evidence": None,
            "detail": "no PAN or client name found; assigned to the addressed engagement"}


# ---------------------------------------------------------------- receiving files

def item_out(it: InboundItem) -> dict:
    return {"id": str(it.id), "engagement_id": str(it.engagement_id), "source": it.source,
            "inbound_email_id": sid(it.inbound_email_id), "external_ref": it.external_ref, "filename": it.filename,
            "sha256": it.sha256, "size_bytes": it.size_bytes, "status": it.status, "reason": it.reason,
            "detection": it.detection, "document_id": sid(it.document_id), "resolved_by": sid(it.resolved_by),
            "resolved_at": it.resolved_at.isoformat() if it.resolved_at else None, "created_at": it.created_at.isoformat()}


def receive_file(c: Ctx, engagement: Engagement, source: str, f: RemoteFile, inbound_email_id: uuid.UUID | None = None) -> InboundItem:
    """Scan -> wrong-client check -> hold or ingest. Each file in its own savepoint (one failure never drops others)."""
    from taxai.documents.api import ingest
    sha = hashlib.sha256(f.data).hexdigest()
    it = InboundItem(firm_id=c.firm_id, engagement_id=engagement.id, source=source, inbound_email_id=inbound_email_id,
                     external_ref=f.external_ref, filename=f.filename[:400], sha256=sha, size_bytes=len(f.data),
                     status="received")
    try:
        mime, _ = scan(f.data, f.filename)
    except ScanError as e:
        it.status, it.reason = "rejected", str(e)
        c.db.add(it)
        c.db.flush()
        audit.record(c.db, c.firm_id, c.user_id, "inbound.rejected", "inbound_item", it.id,
                     after={"filename": it.filename, "reason": it.reason, "source": source})
        return it
    det = detect_client(c.db, engagement, document_text(f.filename, mime, f.data), f.context_text)
    it.detection = det
    held_dup = c.db.scalar(select(InboundItem).where(InboundItem.engagement_id == engagement.id, InboundItem.sha256 == sha,
                                                     InboundItem.status == "held_wrong_client").limit(1))
    if det["verdict"] == "mismatch":
        if held_dup:
            it.status, it.reason = "duplicate", f"same file already held (item {held_dup.id})"
        else:
            key = object_key(c.firm_id, "inbound-held")
            store().put(key, f.data)
            it.storage_key, it.status = key, "held_wrong_client"
            it.reason = f"held for assignment: {det.get('detail')}"
        c.db.add(it)
        c.db.flush()
        audit.record(c.db, c.firm_id, c.user_id, "inbound.held", "inbound_item", it.id,
                     after={"filename": it.filename, "reason": it.reason, "source": source,
                            "suggested_client_id": det.get("suggested_client_id")})
        return it
    with c.db.begin_nested():
        d = ingest(c, engagement.id, f.filename, f.data, source)
    it.document_id = d.id
    if d.status == "duplicate":
        it.status, it.reason = "duplicate", f"exact duplicate of document {d.duplicate_of}"
    else:
        it.status = "ingested"
    c.db.add(it)
    c.db.flush()
    return it


def receive_email(db, provider: str, raw: bytes, envelope_rcpts: list[str]) -> dict:
    from taxai.integrations.common import lookup_firm, system_ctx
    parsed = parse_mime(raw)
    toks = tokens_in(envelope_rcpts + parsed["recipients"])
    for tok in toks:
        firm_id = lookup_firm(db, "integ_inbox_lookup", token_hash(tok))
        if not firm_id:
            continue
        c = system_ctx(db, firm_id)
        ib = db.scalar(select(InboxAddress).where(InboxAddress.token_hash == token_hash(tok)))
        if not ib or not ib.active:
            raise HTTPException(410, "this inbox address has been disabled")
        cs = db.get(IntegrationConsent, ib.consent_id) if ib.consent_id else None
        if not cs or cs.revoked_at:
            raise HTTPException(410, "consent for this inbox has been revoked")
        eng = db.get(Engagement, ib.engagement_id)
        raw_sha = hashlib.sha256(raw).hexdigest()
        prior = db.scalar(select(InboundEmail).where(InboundEmail.raw_sha256 == raw_sha))
        if prior:  # provider retry / replay of the same message: no new files
            return {"accepted": True, "duplicate_delivery": True, "inbound_email_id": str(prior.id),
                    "engagement_id": str(eng.id), "items": []}
        em = InboundEmail(firm_id=firm_id, engagement_id=eng.id, inbox_id=ib.id, provider=provider,
                          message_id=parsed["message_id"], sender=parsed["sender"], subject=parsed["subject"],
                          raw_sha256=raw_sha)
        db.add(em)
        db.flush()
        context = f"{parsed['subject']}\n{parsed['text']}"
        items = [receive_file(c, eng, "email", RemoteFile(f"email:{em.id}:{i}", f["filename"], f["data"], context), em.id)
                 for i, f in enumerate(parsed["files"])]
        em.summary = {"attachments": parsed["attachment_count"],
                      "by_status": {s: sum(1 for x in items if x.status == s) for s in {x.status for x in items}}}
        audit.record(db, firm_id, None, "inbound.email_received", "inbound_email", em.id,
                     after={"sender": parsed["sender"], "attachments": parsed["attachment_count"], **em.summary})
        return {"accepted": True, "inbound_email_id": str(em.id), "engagement_id": str(eng.id),
                "items": [item_out(x) for x in items]}
    raise HTTPException(404, "no active inbox matches the recipients")


# ---------------------------------------------------------------- held items

def assign_item(c: Ctx, item: InboundItem, engagement: Engagement, reason: str) -> InboundItem:
    from taxai.documents.api import ingest
    if item.status != "held_wrong_client":
        raise HTTPException(409, f"item is {item.status}, not held")
    data = store().get(item.storage_key)
    with c.db.begin_nested():
        d = ingest(c, engagement.id, item.filename, data, item.source)
    store().delete(item.storage_key)
    before = {"status": item.status, "engagement_id": item.engagement_id}
    item.storage_key, item.document_id, item.status = None, d.id, "assigned"
    item.resolved_by, item.resolved_at = c.user_id, now()
    item.reason = f"{item.reason} | assigned to {engagement.name}: {reason}"
    audit.record(c.db, c.firm_id, c.user_id, "inbound.assigned", "inbound_item", item.id, before=before,
                 after={"engagement_id": engagement.id, "document_id": d.id, "reason": reason})
    return item


def discard_item(c: Ctx, item: InboundItem, reason: str) -> InboundItem:
    if item.status != "held_wrong_client":
        raise HTTPException(409, f"item is {item.status}, not held")
    store().delete(item.storage_key)
    item.storage_key, item.status, item.resolved_by, item.resolved_at = None, "discarded", c.user_id, now()
    item.reason = f"{item.reason} | discarded: {reason}"
    audit.record(c.db, c.firm_id, c.user_id, "inbound.discarded", "inbound_item", item.id, after={"reason": reason})
    return item
