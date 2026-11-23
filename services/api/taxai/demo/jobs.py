from datetime import datetime

from taxai.demo import service
from taxai.jobs import handler


@handler("demo_purge")
def demo_purge(db, firm_id, payload):
    now = datetime.fromisoformat(payload["now"]) if payload.get("now") else None
    service.purge(db, firm_id, now)
