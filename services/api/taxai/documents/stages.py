"""Core pipeline stage 10: re-validate stored bytes before any parsing (defence in depth)."""
from taxai.documents.scanning import ScanError, scan
from taxai.pipeline import Reject, stage
from taxai.storage import store


@stage(10, "scan")
def scan_stage(db, doc, state):
    data = store().get(doc.storage_key)
    try:
        _, warnings = scan(data, doc.original_filename)
    except ScanError as e:
        store().delete(doc.storage_key)  # never keep rejected content
        raise Reject(str(e))
    state["data"] = data
    if warnings:
        doc.quality_flags = sorted(set((doc.quality_flags or []) + warnings))
