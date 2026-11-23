"""Domain events -> outbound webhooks (F-048). Payloads carry ids and status only, never document content."""
from taxai.hooks import on
from taxai.integrations.webhooks import safe_emit


def _iso(v):
    return v.isoformat() if v is not None else None


@on("document_processed")
def _document_processed(db, doc):
    safe_emit(db, doc.firm_id, "document.processed", {
        "document_id": str(doc.id), "engagement_id": str(doc.engagement_id), "status": doc.status,
        "doc_type": doc.doc_type, "page_count": doc.page_count, "source": doc.source,
        "duplicate_of": str(doc.duplicate_of) if doc.duplicate_of else None})


@on("recon_completed")
def _recon_completed(db, run):
    safe_emit(db, run.firm_id, "recon.completed", {
        "reconciliation_id": str(run.id), "engagement_id": str(run.engagement_id), "kind": run.kind,
        "rule_pack": run.rule_pack, "engine_version": run.engine_version, "summary": run.summary or {},
        "created_at": _iso(run.created_at)})


@on("workpaper_status_changed")
def _workpaper_status_changed(db, wp):
    safe_emit(db, wp.firm_id, "workpaper.status_changed", {
        "workpaper_id": str(wp.id), "engagement_id": str(wp.engagement_id), "status": wp.status,
        "template_code": wp.template_code, "template_version": wp.template_version, "version": wp.version,
        "approved_by": str(wp.approved_by) if wp.approved_by else None, "approved_at": _iso(wp.approved_at)})
