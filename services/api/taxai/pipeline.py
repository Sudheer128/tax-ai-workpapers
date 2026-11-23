"""Document processing pipeline: ordered stages contributed by feature modules.

Core stages: 10 scan (documents/stages.py). Feature modules add e.g. 20 text/OCR,
30 quality, 40 classify, 50 duplicates, 60 extract, 70 transactions, 80 rename.
A stage receives (db, doc, state) and may:
  - raise Reject(reason)  -> document rejected, pipeline stops (no data kept)
  - set state["needs_review"] = True -> document ends in needs_review
Stages must be idempotent: delete-then-insert derived rows for this document.
"""
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from taxai.models import Document


class Reject(Exception):
    pass


@dataclass(order=True)
class Stage:
    order: int
    name: str
    fn: Callable


_stages: dict[str, Stage] = {}


def stage(order: int, name: str):
    def deco(fn):
        _stages[name] = Stage(order, name, fn)
        return fn
    return deco


def stages() -> list[Stage]:
    from taxai.registry import import_all
    import_all()
    return sorted(_stages.values())


def run_pipeline(db: Session, doc: Document) -> dict:
    state: dict = {"needs_review": False, "log": []}
    doc.status, doc.error = "processing", None
    db.flush()
    for st in stages():
        try:
            st.fn(db, doc, state)
            state["log"].append(st.name)
        except Reject as r:
            doc.status, doc.error = "rejected", str(r)
            return state
    doc.status = "needs_review" if state["needs_review"] else "ready"
    return state
