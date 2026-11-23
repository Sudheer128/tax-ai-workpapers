"""Pipeline stage 12 (PLATFORM): defence in depth for G-01. Any non-synthetic document that reaches a demo
firm through a path that skipped the upload hook is rejected and its stored bytes deleted."""
from taxai.models import Firm
from taxai.pipeline import Reject, stage
from taxai.storage import store


@stage(12, "demo_guard")
def demo_guard(db, doc, state):
    f = db.get(Firm, doc.firm_id)
    if f is not None and f.is_demo and doc.source != "demo":
        store().delete(doc.storage_key)
        state.pop("data", None)
        raise Reject("demo workspaces accept the synthetic sample pack only")
