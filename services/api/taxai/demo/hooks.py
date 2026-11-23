"""G-01 guardrail: demo workspaces never accept real-data uploads (synthetic sample only)."""
from fastapi import HTTPException

from taxai.hooks import on
from taxai.models import Firm

DEMO_UPLOAD_REFUSED = ("This is a demo workspace for synthetic sample documents only. Please don't upload real "
                       "client data here; create a free account for secure intake.")


@on("before_upload")
def refuse_real_uploads_in_demo(c, engagement_id, n_files):
    f = c.db.get(Firm, c.firm_id)
    if f is not None and f.is_demo:
        raise HTTPException(403, DEMO_UPLOAD_REFUSED)
