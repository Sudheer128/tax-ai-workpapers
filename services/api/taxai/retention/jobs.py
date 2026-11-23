from taxai.jobs import handler
from taxai.retention import service


@handler("retention_sweep")
def retention_sweep(db, firm_id, payload):
    """Idempotent: re-running deletes nothing new (already-deleted rows are gone)."""
    service.sweep(db, firm_id)
