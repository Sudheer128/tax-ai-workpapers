import re
import uuid

from fastapi import HTTPException
from sqlalchemy import select

from taxai.deps import Ctx
from taxai.models import Client, ClientDataConsent, Engagement, Firm

FY_RE = re.compile(r"^(\d{4})-(\d{2})$")


def tax_law_for(fy: str) -> str:
    """Income-tax Act 2025 applies from tax year 2026-27 (1 Apr 2026); earlier years use the 1961 Act."""
    m = FY_RE.match(fy)
    if not m or (int(m.group(1)) + 1) % 100 != int(m.group(2)):
        raise HTTPException(422, "financial_year must look like 2025-26")
    return "ITA2025" if int(m.group(1)) >= 2026 else "ITA1961"


def get_engagement(c: Ctx, engagement_id: uuid.UUID) -> Engagement:
    """Fetch an engagement the caller may see. RLS already limits to the firm;
    client-role users are further limited to their own client."""
    e = c.db.get(Engagement, engagement_id)
    if not e or (c.role == "client" and e.client_id != c.client_id):
        raise HTTPException(404, "engagement not found")
    return e


def get_client(c: Ctx, client_id: uuid.UUID) -> Client:
    cl = c.db.get(Client, client_id)
    if not cl or (c.role == "client" and cl.id != c.client_id):
        raise HTTPException(404, "client not found")
    return cl


# ---------------------------------------------------------------- client data consent (3-step journey, step 1)

CONSENT_VERSION = "2026-12-v1"
CONSENT_STATEMENT = (
    "I confirm that our firm is authorised by this client to upload and process their documents in this workspace, "
    "including by the AI providers enabled in Settings > AI, for the engagements we perform for them."
)
# Sources where a firm user brings the client's documents in. The client's own portal uploads, and connectors
# with their own consent record (email/Drive/Outlook), are not gated here.
CONSENT_SOURCES = {"upload", "mobile", "api"}


def consent_required(db, firm_id) -> bool:
    f = db.get(Firm, firm_id)
    if f is None or f.is_demo:  # demo firms only ever hold synthetic documents
        return False
    return bool((f.settings or {}).get("require_client_consent", True))


def active_consent(db, client_id) -> ClientDataConsent | None:
    return db.scalar(select(ClientDataConsent).where(ClientDataConsent.client_id == client_id,
                                                     ClientDataConsent.withdrawn_at.is_(None))
                     .order_by(ClientDataConsent.accepted_at.desc()).limit(1))


def require_upload_consent(c: Ctx, engagement: Engagement, source: str) -> None:
    if c.role == "client" or source not in CONSENT_SOURCES or not consent_required(c.db, c.firm_id):
        return
    if active_consent(c.db, engagement.client_id) is None:
        raise HTTPException(428, {"message": "Confirm that the firm is authorised to process this client's documents "
                                             "before uploading (client data consent).",
                                  "code": "client_consent_required", "client_id": str(engagement.client_id)})
