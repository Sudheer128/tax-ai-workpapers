"""Roll-forward from the prior engagement (F-026).

Copies the template choice, account mappings, notes and schedules of the prior engagement as
drafts. Every carried item is STALE until a person verifies it against current-year values;
stale items show on the workpaper's Roll-forward sheet and in the completeness score.
"""
from __future__ import annotations

import re
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from taxai import audit
from taxai.models import Engagement, Transaction, Workpaper
from taxai.workpapers import engine, inputs, templates
from taxai.workpapers.models import RollForwardItem, WpNote

MAX_SCHEDULE_ROWS = 500


class RollForwardError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()[:120]


def _prior_workpapers(db: Session, prior_id) -> list[Workpaper]:
    wps = db.scalars(select(Workpaper).where(Workpaper.engagement_id == prior_id)
                     .order_by(Workpaper.template_code, Workpaper.version.desc())).all()
    chosen: dict[str, Workpaper] = {}
    for wp in wps:  # prefer the latest approved version, else the latest version
        cur = chosen.get(wp.template_code)
        if cur is None or (wp.status == "approved" and cur.status != "approved"):
            chosen[wp.template_code] = wp
    return list(chosen.values())


def _upsert(db: Session, firm_id, eng_id, prior_id, kind: str, key: str, payload: dict) -> tuple[RollForwardItem, bool]:
    it = db.scalar(select(RollForwardItem).where(RollForwardItem.engagement_id == eng_id, RollForwardItem.kind == kind,
                                                 RollForwardItem.key == key))
    if it is None:
        it = RollForwardItem(firm_id=firm_id, engagement_id=eng_id, from_engagement_id=prior_id, kind=kind, key=key,
                             payload=payload, stale=True)
        db.add(it)
        return it, True
    if it.stale:  # re-running refreshes drafts but never discards a person's verification
        it.payload, it.from_engagement_id = payload, prior_id
    return it, False


def _schedule_payloads(wp: Workpaper, snap: dict) -> list[tuple[str, dict]]:
    spec = wp.manifest.get("spec") or {}
    if spec.get("builder") != "dsl":
        return []
    tpl = spec["template"]
    b = engine.DslBuilder(tpl, snap)
    b.compute_values()
    out = []
    for sh in tpl["sheets"]:
        for blk in sh["blocks"]:
            if blk["type"] != "schedule":
                continue
            cols = [c for c in blk["columns"] if c.get("total")]
            if not cols:
                continue
            ref_type = "transaction" if blk["source"] == "transactions" else "field"
            rows = []
            all_rows = b.rows_for(blk)
            for r in all_rows[:MAX_SCHEDULE_ROWS]:
                values = {c["key"]: v for c in cols if isinstance(v := b.value_of(blk, r, c["field"]), int)}
                b.link(ref_type, r)
                if ref_type == "transaction":
                    label = " ".join(x for x in (r.get("txn_date") or "", r.get("counterparty") or r.get("description") or "") if x)
                else:
                    label = f"{r['document']}: {r['field_key']}"
                rows.append({"label": label[:200], "values": values, "ref": [ref_type, r["id"]],
                             "evidence": {k: v for k, v in b.model.ref_index[f"{ref_type}:{r['id']}"].items()
                                          if k not in ("ref_type", "ref_id")}})
            out.append((f"{tpl['code']}:{blk['id']}", {
                "template_code": tpl["code"], "template_version": tpl["version"], "block_id": blk["id"],
                "title": blk.get("title") or blk["id"], "prior_workpaper_id": str(wp.id),
                "columns": [{"key": c["key"], "header": c["header"]} for c in cols],
                "rows": rows, "truncated": len(all_rows) > MAX_SCHEDULE_ROWS,
                "prior_totals": {c["key"]: b.values[f"{blk['id']}.total.{c['key']}"] for c in cols}}))
    return out


def roll_forward(db: Session, firm_id: uuid.UUID, eng: Engagement, prior: Engagement, actor_id) -> dict:
    if prior.id == eng.id:
        raise RollForwardError(422, "cannot roll forward from the same engagement")
    if prior.client_id != eng.client_id:
        raise RollForwardError(422, "prior engagement belongs to a different client")
    from taxai.workpapers.service import load_snapshot
    created = Counter()
    # 1. template choice + schedules
    for wp in _prior_workpapers(db, prior.id):
        _, new = _upsert(db, firm_id, eng.id, prior.id, "template", wp.template_code,
                         {"template_code": wp.template_code, "template_version": wp.template_version,
                          "prior_workpaper_id": str(wp.id), "prior_status": wp.status})
        created["template"] += new
        try:
            snap = load_snapshot(wp)
        except Exception:
            continue
        for key, payload in _schedule_payloads(wp, snap):
            _, new = _upsert(db, firm_id, eng.id, prior.id, "schedule", key, payload)
            created["schedule"] += new
    # 2. account mappings learnt from the prior year's coded transactions
    votes: dict[tuple[str, str], Counter] = defaultdict(Counter)
    for t in db.scalars(select(Transaction).where(Transaction.engagement_id == prior.id,
                                                  Transaction.superseded.is_(False),
                                                  Transaction.account_code.is_not(None))):
        m = _norm(t.counterparty) or _norm(t.description)
        if m:
            votes[(t.source_kind, m)][t.account_code] += 1
    for (kind, m), c in sorted(votes.items()):
        code, n = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0]
        _, new = _upsert(db, firm_id, eng.id, prior.id, "account_mapping", f"{kind}|{m}"[:200],
                         {"source_kind": kind, "match": m, "account_code": code, "occurrences": n,
                          "alternatives": {k: v for k, v in c.items() if k != code}})
        created["account_mapping"] += new
    # 3. notes
    existing = {n.rolled_from_id for n in db.scalars(select(WpNote).where(WpNote.engagement_id == eng.id))}
    for n in db.scalars(select(WpNote).where(WpNote.engagement_id == prior.id).order_by(WpNote.created_at)):
        if n.id in existing:
            continue
        db.add(WpNote(firm_id=firm_id, engagement_id=eng.id, title=n.title, body=n.body, stale=True,
                      rolled_from_id=n.id, created_by=actor_id))
        created["note"] += 1
    if eng.prior_engagement_id is None:
        eng.prior_engagement_id = prior.id
    db.flush()
    audit.record(db, firm_id, actor_id, "workpaper.rolled_forward", "engagement", eng.id,
                 after={"from_engagement_id": str(prior.id), "created": dict(created)})
    return {"from_engagement_id": str(prior.id), "created": dict(created), **listing(db, eng.id)}


def item_out(i: RollForwardItem) -> dict:
    return {"id": str(i.id), "kind": i.kind, "key": i.key, "stale": i.stale, "payload": i.payload,
            "current": i.current, "from_engagement_id": str(i.from_engagement_id),
            "verified_by": str(i.verified_by) if i.verified_by else None,
            "verified_at": i.verified_at.isoformat() if i.verified_at else None, "draft": True}


def note_out(n: WpNote) -> dict:
    return {"id": str(n.id), "title": n.title, "body": n.body, "stale": n.stale,
            "rolled_from_id": str(n.rolled_from_id) if n.rolled_from_id else None,
            "verified_at": n.verified_at.isoformat() if n.verified_at else None}


def listing(db: Session, eng_id) -> dict:
    items = db.scalars(select(RollForwardItem).where(RollForwardItem.engagement_id == eng_id)
                       .order_by(RollForwardItem.kind, RollForwardItem.key)).all()
    notes = db.scalars(select(WpNote).where(WpNote.engagement_id == eng_id).order_by(WpNote.created_at)).all()
    return {"items": [item_out(i) for i in items], "notes": [note_out(n) for n in notes],
            "stale_count": sum(i.stale for i in items) + sum(n.stale for n in notes)}


def verify_item(db: Session, firm_id, it: RollForwardItem, actor_id) -> RollForwardItem:
    """Clear the stale flag. Schedules are verified against the current year's own values, which
    must exist; the current totals are captured next to the prior-year ones."""
    if not it.stale:
        raise RollForwardError(409, "item already verified")
    eng = db.get(Engagement, it.engagement_id)
    current = None
    if it.kind == "schedule":
        p = it.payload
        tpl, _ = templates.resolve(db, firm_id, p["template_code"])
        blk = next((b for sh in tpl["sheets"] for b in sh["blocks"] if b.get("id") == p["block_id"]), None)
        if blk is None:
            raise RollForwardError(409, "the current template no longer has this schedule")
        snap = inputs.load(db, eng)
        b = engine.DslBuilder(tpl, snap)
        b.compute_values()
        n = len(b.rows_for(blk))
        if n == 0:
            raise RollForwardError(409, "no current-year values to verify this schedule against yet")
        current = {"rows": n, "totals": {c["key"]: b.values[f"{blk['id']}.total.{c['key']}"] for c in p["columns"]},
                   "input_hash": inputs.snapshot_hash(snap)}
    it.current = current or {"confirmed": True}
    it.stale = False
    it.verified_by, it.verified_at = actor_id, datetime.now(timezone.utc)
    audit.record(db, firm_id, actor_id, "rollforward.verified", "rollforward_item", it.id,
                 before={"stale": True}, after={"stale": False, "current": it.current})
    return it


def verify_note(db: Session, firm_id, n: WpNote, actor_id) -> WpNote:
    if not n.stale:
        raise RollForwardError(409, "note already verified")
    n.stale = False
    n.verified_by, n.verified_at = actor_id, datetime.now(timezone.utc)
    audit.record(db, firm_id, actor_id, "note.verified", "wp_note", n.id, before={"stale": True}, after={"stale": False})
    return n
