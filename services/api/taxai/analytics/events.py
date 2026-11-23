"""Privacy-safe product events (F-064).

Only allowlisted event names and property keys are stored. Property values must be booleans,
small integers or short enum-like tokens; anything that looks like an identifier (PAN, Aadhaar,
GSTIN, account number, email, phone) is dropped, as is any free text. No document content,
client names or ids of business records are ever stored. Firms can opt out (`analytics_opt_out`),
and anonymous visitors opt out with `DNT: 1` / `Sec-GPC: 1` or `opt_out: true`.
"""
import re
import uuid

from sqlalchemy.orm import Session

from taxai.ai.gateway import redact
from taxai.models import AnalyticsEvent, Firm

# event name -> funnel step (None = not a funnel step)
EVENTS: dict[str, str | None] = {
    "landing_viewed": None,
    "demo_started": "sample",
    "sample_workbook_downloaded": "sample",
    "checklist_tool_used": "sample",
    "bank_rec_tool_used": "sample",
    "sample_run": "upload",
    "upload_completed": "upload",
    "document_processed": "upload",
    "review_opened": "review",
    "field_reviewed": "review",
    "exception_resolved": "review",
    "review_completed": "review",
    "workpaper_generated": "export",
    "export_downloaded": "export",
    "demo_export": "export",
    "session_started": None,
    "signup_completed": None,
    "engagement_created": None,
    "share_link_created": None,
    "share_link_viewed": None,
    "referral_clicked": None,
    "referral_redeemed": None,
    "checkout_started": None,
    "plan_changed": None,
}

FUNNEL = ["sample", "upload", "review", "export", "return"]

ALLOWED_PROPS = {
    "step", "source", "channel", "plan", "status", "engagement_type", "doc_type", "tax_law", "platform",
    "doc_count", "page_count", "duration_ms", "is_demo", "utm_source", "utm_medium", "utm_campaign",
    "app_version", "screen", "kind", "result",
}
_TOKEN = re.compile(r"^[A-Za-z0-9_.\-]{1,40}$")
_ANON = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")


class AnalyticsRejected(ValueError):
    pass


def clean_props(props: dict | None) -> tuple[dict, list[str]]:
    """Returns (safe_props, dropped_keys)."""
    safe, dropped = {}, []
    for k, v in (props or {}).items():
        ok = k in ALLOWED_PROPS
        if ok and isinstance(v, bool):
            pass
        elif ok and isinstance(v, int):
            ok = abs(v) < (10**9 if k == "duration_ms" else 10**6)  # long numbers could be identifiers
        elif ok and isinstance(v, str):
            ok = bool(_TOKEN.match(v)) and redact(v)[0] == v and not re.search(r"\d{6,}", v)
        else:
            ok = False
        if ok:
            safe[k] = v
        else:
            dropped.append(k)
    return safe, dropped


def firm_opted_out(db: Session, firm_id) -> bool:
    if firm_id is None:
        return False
    f = db.get(Firm, firm_id)
    return bool(f and (f.settings or {}).get("analytics_opt_out"))


def track(db: Session, event: str, props: dict | None = None, *, firm_id: uuid.UUID | None = None,
          anon_id: str | None = None, opt_out: bool = False) -> AnalyticsEvent | None:
    """Record one event. Returns None when the actor opted out. Raises AnalyticsRejected for unknown events."""
    if event not in EVENTS:
        raise AnalyticsRejected(f"event '{event}' is not allowlisted")
    if opt_out or firm_opted_out(db, firm_id):
        return None
    if anon_id is not None and not _ANON.match(anon_id):
        anon_id = None
    safe, _ = clean_props(props)
    ev = AnalyticsEvent(firm_id=firm_id, anon_id=anon_id, event=event, props=safe)
    db.add(ev)
    return ev
