import re
import uuid

from fastapi import HTTPException

from taxai.deps import Ctx
from taxai.models import Client, Engagement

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
