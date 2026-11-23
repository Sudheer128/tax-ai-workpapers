"""Server-side funnel events. Only ids-free, content-free props are sent (see events.clean_props)."""
from taxai.analytics.events import track
from taxai.hooks import on
from taxai.models import Firm


def _demo(db, firm_id) -> bool:
    f = db.get(Firm, firm_id)
    return bool(f and f.is_demo)


@on("engagement_created")
def engagement_created(db, engagement):
    track(db, "engagement_created", {"engagement_type": engagement.engagement_type,
                                      "is_demo": _demo(db, engagement.firm_id)}, firm_id=engagement.firm_id)


@on("document_processed")
def document_processed(db, doc):
    track(db, "document_processed", {"doc_type": doc.doc_type or "unknown", "source": doc.source, "status": doc.status,
                                      "is_demo": _demo(db, doc.firm_id)}, firm_id=doc.firm_id)


@on("workpaper_status_changed")
def workpaper_status(db, wp):
    track(db, "workpaper_generated", {"status": wp.status, "is_demo": _demo(db, wp.firm_id)}, firm_id=wp.firm_id)


@on("exception_resolved")
def exception_resolved(db, exc):
    track(db, "exception_resolved", {"status": exc.status, "is_demo": _demo(db, exc.firm_id)}, firm_id=exc.firm_id)
