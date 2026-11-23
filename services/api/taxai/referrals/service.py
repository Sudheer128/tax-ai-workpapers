"""Referral codes and rewards (F-065).

Codes are self-locating: the first 26 characters are the referrer firm id (base32), so the public
endpoint can open exactly that firm's tenant context without any cross-tenant search.

Reward rule (deliberately simple and data-blind): a fixed number of credits for each qualified signup
attribution. The rule takes only the attribution event as input; it never looks at the referred firm's
clients, documents, amounts or usage.
"""
import base64
import re
import secrets
import uuid

from sqlalchemy.orm import Session

from taxai.referrals.models import ReferralAttribution

REWARD_CREDITS_PER_SIGNUP = 200
CODE_RE = re.compile(r"^([a-z2-7]{26})-([a-z0-9]{6})$")


def new_code(firm_id: uuid.UUID) -> str:
    head = base64.b32encode(firm_id.bytes).decode().rstrip("=").lower()
    tail = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(6))
    return f"{head}-{tail}"


def firm_of(code: str) -> uuid.UUID | None:
    m = CODE_RE.match(code or "")
    if not m:
        return None
    try:
        return uuid.UUID(bytes=base64.b32decode(m.group(1).upper() + "======"))
    except (ValueError, base64.binascii.Error):
        return None


def reward_for(attribution: ReferralAttribution) -> int:
    """Credits earned by one attribution event. Input is the event only (no client data)."""
    return REWARD_CREDITS_PER_SIGNUP if attribution.event == "signup" and attribution.referred_firm_id else 0


def apply_reward(db: Session, attribution: ReferralAttribution) -> int:
    from taxai.billing.service import grant
    credits = reward_for(attribution)
    if credits:
        grant(db, attribution.firm_id, credits, "referral", str(attribution.id))
    return credits
