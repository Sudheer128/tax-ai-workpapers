"""Idempotent background jobs (F-054).

- `enqueue()` records a JobRun keyed by an idempotency key; the same key never runs twice
  once it succeeded. Dispatch happens only after the enqueuing transaction commits.
- Handlers receive a tenant-bound session and MUST be idempotent: they replace derived rows
  for their input instead of appending, so a retry never duplicates financial lines.
- Queue: a Redis list + delayed-retry sorted set (works on Windows, no fork needed).
  With TAXAI_JOBS_INLINE=true jobs run synchronously after commit (tests, single process).
"""
import json
import logging
import time
import traceback
import uuid
from collections.abc import Callable

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from taxai.config import get_settings
from taxai.db import tenant_session
from taxai.models import JobRun, utcnow

log = logging.getLogger("taxai.jobs")

QUEUE = "taxai:jobs"
DELAYED = "taxai:jobs:delayed"
MAX_ATTEMPTS = 3

_handlers: dict[str, Callable[[Session, uuid.UUID, dict], None]] = {}


def handler(kind: str):
    def deco(fn):
        _handlers[kind] = fn
        return fn
    return deco


def enqueue(db: Session, firm_id: uuid.UUID, kind: str, key: str, payload: dict | None = None) -> JobRun:
    idem = f"{kind}:{key}"
    jr = db.scalar(select(JobRun).where(JobRun.idempotency_key == idem))
    if jr is None:
        jr = JobRun(firm_id=firm_id, kind=kind, idempotency_key=idem, payload=payload or {})
        db.add(jr)
        db.flush()
    elif jr.status in ("done", "running"):
        return jr
    else:
        jr.status = "queued"
        jr.payload = payload or jr.payload
    db.info.setdefault("pending_jobs", []).append((jr.id, firm_id))
    return jr


@event.listens_for(Session, "after_commit")
def _dispatch_after_commit(session: Session) -> None:
    if session.get_nested_transaction() is not None:  # savepoint released; wait for the real commit
        return
    pending = session.info.pop("pending_jobs", [])
    if not pending:
        return
    if get_settings().jobs_inline:
        for job_id, firm_id in pending:
            run_job(job_id, firm_id)
    else:
        r = _redis()
        for job_id, firm_id in pending:
            r.lpush(QUEUE, json.dumps({"job_id": str(job_id), "firm_id": str(firm_id)}))


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session: Session) -> None:
    if session.get_nested_transaction() is None:
        session.info.pop("pending_jobs", None)


def _redis():
    import redis
    return redis.Redis.from_url(get_settings().redis_url)


def run_job(job_id: uuid.UUID, firm_id: uuid.UUID) -> str:
    from taxai.registry import import_all_jobs
    import_all_jobs()
    with tenant_session(firm_id) as db:
        jr = db.get(JobRun, job_id, with_for_update={"skip_locked": True})
        if jr is None or jr.status == "done":
            return "skipped"
        jr.status, jr.attempts = "running", jr.attempts + 1
        kind, payload, attempts = jr.kind, dict(jr.payload), jr.attempts
    fn = _handlers.get(kind)
    try:
        if fn is None:
            raise RuntimeError(f"no handler for job kind '{kind}'")
        with tenant_session(firm_id) as db:
            fn(db, firm_id, payload)
            db.get(JobRun, job_id).status = "done"
        return "done"
    except Exception as e:  # recorded, retried with backoff, never silently lost
        log.exception("job %s failed", job_id)
        retry = attempts < MAX_ATTEMPTS and not get_settings().jobs_inline
        with tenant_session(firm_id) as db:
            jr = db.get(JobRun, job_id)
            jr.status = "queued" if retry else "failed"
            jr.error = f"{type(e).__name__}: {e}"[:2000]
            on_fail = _handlers.get(f"{kind}:failed")
            if on_fail and not retry:
                on_fail(db, firm_id, {**payload, "error": jr.error})
        if retry:
            _redis().zadd(DELAYED, {json.dumps({"job_id": str(job_id), "firm_id": str(firm_id)}): time.time() + 5 * 3 ** attempts})
        return "failed"


def redis_errors() -> tuple[type[Exception], ...]:
    import redis
    return (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError)


def worker_loop() -> None:  # pragma: no cover - long-running process
    r = _redis()
    log.info("worker started")
    while True:
        now = time.time()
        try:
            for item in r.zrangebyscore(DELAYED, 0, now):
                if r.zrem(DELAYED, item):
                    r.lpush(QUEUE, item)
            got = r.brpop(QUEUE, timeout=2)
        except redis_errors() as e:  # a Redis blip (e.g. host under memory pressure) must not kill the worker
            log.warning("redis unavailable (%s); retrying", type(e).__name__)
            time.sleep(2)
            continue
        if not got:
            continue
        msg = json.loads(got[1])
        try:
            run_job(uuid.UUID(msg["job_id"]), uuid.UUID(msg["firm_id"]))
        except Exception:
            log.error("worker error: %s", traceback.format_exc())
