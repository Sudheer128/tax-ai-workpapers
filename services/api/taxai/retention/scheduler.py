"""Daily scheduler entry point: `python -m taxai.retention.scheduler` (cron / ECS scheduled task).

Enqueues one idempotent job per firm per day: `retention_sweep` for every real firm and `demo_purge` for
demo firms older than 24 h, and removes the empty tombstone rows of already-purged demo firms.
Listing firm ids needs the owner connection (RLS hides other tenants from the app role); all deletion
work itself runs per firm under that firm's RLS context.
"""
from datetime import datetime, timezone

from sqlalchemy import create_engine, text

from taxai.config import get_settings
from taxai.db import tenant_session
from taxai.jobs import enqueue


def firm_rows(owner_url: str | None = None) -> list[tuple]:
    eng = create_engine(owner_url or get_settings().owner_database_url, future=True)
    try:
        with eng.connect() as c:
            return [tuple(r) for r in c.execute(text(
                "select id, is_demo, created_at, coalesce((settings->>'purged')::boolean, false) from firms"))]
    finally:
        eng.dispose()


def run_daily(now: datetime | None = None, owner_url: str | None = None, only: set | None = None) -> dict:
    """`only` limits the run to some firm ids (tests / manual reruns)."""
    from taxai.demo.service import DEMO_TTL
    from taxai.models import Firm
    now = now or datetime.now(timezone.utc)
    day = now.strftime("%Y-%m-%d")
    counts = {"retention_sweep": 0, "demo_purge": 0, "tombstones_removed": 0}
    for fid, is_demo, created_at, purged in firm_rows(owner_url):
        if only is not None and fid not in only:
            continue
        if is_demo and purged:
            with tenant_session(fid) as db:
                f = db.get(Firm, fid)
                if f is not None:
                    db.delete(f)  # cascades the remaining job / audit bookkeeping for this demo
            counts["tombstones_removed"] += 1
            continue
        with tenant_session(fid) as db:
            if is_demo and created_at <= now - DEMO_TTL:
                enqueue(db, fid, "demo_purge", str(fid), {"now": now.isoformat()})
                counts["demo_purge"] += 1
            elif not is_demo:
                enqueue(db, fid, "retention_sweep", f"{fid}:{day}", {})
                counts["retention_sweep"] += 1
    return counts


if __name__ == "__main__":  # pragma: no cover
    print(run_daily())
