from taxai.jobs import handler
from taxai.models import Document
from taxai.pipeline import run_pipeline


@handler("process_document")
def process_document(db, firm_id, payload):
    doc = db.get(Document, payload["document_id"])
    if doc is None or doc.status in ("rejected", "duplicate"):
        return
    run_pipeline(db, doc)
    from taxai.hooks import fire
    fire("document_processed", db, doc)


@handler("process_document:failed")
def process_failed(db, firm_id, payload):
    doc = db.get(Document, payload["document_id"])
    if doc is not None:
        doc.status, doc.error = "failed", payload.get("error")
